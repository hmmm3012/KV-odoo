#!/usr/bin/env perl
# Runs a command while holding one of a few machine-wide verify slots, so that
# parallel worktrees do not slow each other down.
# Usage: verify-slot.pl <command> [args...]
# KBS_VERIFY_SLOTS: number of slots; 0 disables the limit. When unset, the number in
#   ~/.config/kbs/verify-slots is used, and without that file there is 1 slot.
# KBS_VERIFY_SLOT_WAIT: seconds to wait for a slot before failing with exit code 75 (default 900).
# KBS_VERIFY_SLOT_DIR: another lock directory, only for testing this script.
# The same file is used in several repos; the canonical copy is in kbs-ai-platform. Keep the copies identical.
use strict;
use warnings;
use Fcntl qw(:flock F_SETFD);

die "usage: verify-slot.pl <command> [args...]\n" unless @ARGV;
my $file = ($ENV{HOME} // '') . '/.config/kbs/verify-slots';
my ($slots, $source) = ($ENV{KBS_VERIFY_SLOTS}, 'KBS_VERIFY_SLOTS');
if (!defined $slots && -e $file) {
    open(my $fh, '<', $file) or die "verify-slot: $file: $!\n";
    ($slots, $source) = (<$fh> // '', $file);
    $slots =~ s/^\s+|\s+$//g;
}
$slots //= 1;
my $wait = $ENV{KBS_VERIFY_SLOT_WAIT} // 900;
$slots =~ /^\d+$/ or die "verify-slot: $source must be a whole number\n";
$wait =~ /^\d+$/ or die "verify-slot: KBS_VERIFY_SLOT_WAIT must be a whole number\n";

# Nested calls and CI run straight away.
if ($ENV{KBS_VERIFY_SLOT_HELD} || $ENV{CI} || $slots == 0) {
    exec { $ARGV[0] } @ARGV or die "verify-slot: cannot run $ARGV[0]: $!\n";
}

my $dir = $ENV{KBS_VERIFY_SLOT_DIR} // "/tmp/kbs-verify-slots-$>";
mkdir $dir, 0700;
die "verify-slot: $dir is not a private directory\n" if -l $dir || !-d $dir || !-o $dir;

my ($held, $announced);
my $start = time;
until ($held) {
    for my $n (1 .. $slots) {
        open(my $fh, '>>', "$dir/$n.lock") or die "verify-slot: $dir/$n.lock: $!\n";
        if (flock($fh, LOCK_EX | LOCK_NB)) { $held = $fh; last; }
        close $fh;
    }
    last if $held;
    if (time - $start >= $wait) {
        print STDERR "verify-slot: no free slot after ${wait}s, so nothing was run (limit: $slots at once)\n"
            . "  why: another full verify still holds the slot; see who with: lsof $dir/*.lock\n"
            . "  fix: run it again later, or wait longer with KBS_VERIFY_SLOT_WAIT=<seconds>\n";
        exit 75;
    }
    print STDERR "verify-slot: all slots are taken (limit: $slots at once), waiting up to ${wait}s\n"
        unless $announced++;
    sleep 1;
}

$ENV{KBS_VERIFY_SLOT_HELD} = 1;
my ($pid, $signalled);
for my $sig (qw(INT TERM HUP)) {
    $SIG{$sig} = sub { $signalled = 1; kill $sig, $pid if $pid };
}
$pid = fork // die "verify-slot: fork: $!\n";
if (!$pid) {
    $SIG{$_} = 'DEFAULT' for qw(INT TERM HUP);
    # The command keeps the lock open too, so the slot stays taken if only this process is killed.
    fcntl($held, F_SETFD, 0) or die "verify-slot: fcntl: $!\n";
    exec { $ARGV[0] } @ARGV or do {
        print STDERR "verify-slot: cannot run $ARGV[0]: $!\n";
        exit 127;
    };
}
1 while waitpid($pid, 0) == -1 && $!{EINTR};
my $status = $?;
# The command is done: free the slot even if it left a background process that has the lock open.
# After a signal its own children may still be running, so then the slot goes when the last one ends.
flock($held, LOCK_UN) unless $signalled || $status & 127;
exit($status & 127 ? 128 + ($status & 127) : $status >> 8);
