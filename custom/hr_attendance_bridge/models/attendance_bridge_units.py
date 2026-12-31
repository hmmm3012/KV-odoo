# -*- coding: utf-8 -*-

import re
from collections import Counter

from odoo import api, models
from odoo.fields import Domain

from odoo.addons.hr_attendance_bridge.models.attendance_bridge import BridgeHttpError

MAX_UNIT_OPTIONS = 8
# Words people put in front of a unit name that do not identify it.
UNIT_PREFIXES = (
    ("bai", "do", "xe"),
    ("bai", "giu", "xe"),
    ("bai", "xe"),
    ("bai",),
    ("phong", "ban"),
    ("phong",),
    ("bo", "phan"),
    ("toa", "nha"),
)
UNIT_SYNONYMS = {"hcns": ("hanh", "chinh", "nhan", "su")}
FILLER_WORDS = {"va"}


class HrAttendanceBridgeUnits(models.AbstractModel):
    """Resolve what a user calls a parking lot or department.

    Lots and departments are both hr.department, and the web timesheet wizard
    accepts either. Only units the user may already read are matched, listed or
    suggested.
    """

    _inherit = "hr.attendance.bridge"

    # -- scope ----------------------------------------------------------
    @api.model
    def _visible_units(self, env):
        """Active departments the delegated user may choose, as a sudo recordset."""
        user = env.user
        Department = env["hr.department"]
        domain = [("company_id", "in", list(env.companies.ids) + [False])]
        if (
            user.has_group("hr_attendance.group_hr_attendance_officer")
            or user.has_group("base.group_system")
            # Set by the HR lists only, after they checked the HR right.
            or (
                self.env.context.get("bridge_hr_units")
                and (self._is_hr_user() or self._can_read_contracts())
            )
        ):
            # The user's record rules still apply: an HR account can be limited
            # to some departments. Not a plain search as the user, because the
            # attendance officer group alone has no model access to departments.
            rules = env["ir.rule"].with_user(user)._compute_domain("hr.department", "read")
            return Department.sudo().search(Domain(rules) & Domain(domain))
        if user.has_group("hr_attendance_portal.group_hr_attendance_site_captain"):
            allowed = list(user._hr_site_captain_department_ids())
            return Department.sudo().search(domain + [("id", "in", allowed)])
        raise BridgeHttpError(403, "forbidden", "User không có quyền đọc chấm công.")

    # -- names ----------------------------------------------------------
    @api.model
    def _unit_words(self, value):
        text = re.sub(r"[^0-9a-z]+", " ", self._fold_text(value))
        return [word for word in text.split() if word not in FILLER_WORDS]

    @api.model
    def _unit_core(self, words):
        for prefix in UNIT_PREFIXES:
            if len(words) > len(prefix) and tuple(words[: len(prefix)]) == prefix:
                return words[len(prefix) :]
        return words

    @api.model
    def _unit_variants(self, words):
        variants = [words]
        if any(word in UNIT_SYNONYMS for word in words):
            variants.append(
                [part for word in words for part in UNIT_SYNONYMS.get(word, (word,))]
            )
        return variants

    @api.model
    def _unit_names(self, department):
        """Every name Odoo has for the unit: each language, then its workplace.

        The web client shows the translated name, so "Phòng Nhân sự" on screen
        can be "Phòng HCNS" in the source language.
        """
        names = []
        for code in ["en_US"] + self.env["res.lang"].sudo().search([]).mapped("code"):
            name = department.with_context(lang=code).name
            if name and name not in names:
                names.append(name)
        location = department.attendance_location_id.name
        if location and location not in names:
            names.append(location)
        return names

    @api.model
    def _unit_labels(self, units):
        """{id: label}; the company is added only when two names look the same.

        A label given back as a query must find that same unit.
        """
        cores = {
            unit.id: tuple(self._unit_core(self._unit_words(unit.name))) for unit in units
        }
        counts = Counter(cores.values())
        labels = {
            unit.id: f"{unit.name} ({unit.company_id.name})"
            if counts[cores[unit.id]] > 1 and unit.company_id
            else unit.name or ""
            for unit in units
        }
        # Two units with one name in one company: number them.
        repeated = Counter(labels.values())
        seen = Counter()
        for unit in units.sorted("id"):
            label = labels[unit.id]
            if repeated[label] > 1:
                seen[label] += 1
                labels[unit.id] = f"{label} #{seen[label]}"
        return labels

    # -- matching -------------------------------------------------------
    @api.model
    def _is_abbreviation(self, letters, words):
        """True when letters are the start of every word in order.

        "abt" -> AEON Bình Tân, "phcns" -> Phòng HCNS, "aeonbt" -> AEON Bình Tân.
        """
        if not words:
            return not letters
        first = words[0]
        size = 0
        while size < min(len(first), len(letters)) and first[size] == letters[size]:
            size += 1
        return any(
            self._is_abbreviation(letters[taken:], words[1:])
            for taken in range(size, 0, -1)
        )

    @api.model
    def _unit_match_tiers(self, query_words):
        """Predicates from strictest to loosest; the first tier with a hit wins."""
        queries = self._unit_variants(query_words)
        cores = [self._unit_core(query) for query in queries]

        def phrase(needles, words):
            text = " " + " ".join(words)
            return any(" " + " ".join(needle) in text for needle in needles)

        def all_words(needles, words):
            return any(
                all(any(word.startswith(part) for word in words) for part in needle)
                for needle in needles
            )

        letters = "".join(query_words)
        return {
            "exact": [
                # "Phòng X" prefers a unit really called "Phòng X"; a bare "X"
                # means either, so both are kept.
                lambda words: queries != cores and words in queries,
                lambda words: self._unit_core(words) in cores,
            ],
            "loose": [
                lambda words: phrase(queries, words),
                lambda words: phrase(cores, words),
                lambda words: all_words(cores, words),
                lambda words: len(letters) >= 3
                and len(words) > 1
                and (
                    self._is_abbreviation(letters, words)
                    or self._is_abbreviation(letters, self._unit_core(words))
                ),
            ],
        }

    @api.model
    def _match_units(self, units, tiers):
        names = {
            unit.id: [
                variant
                for name in self._unit_names(unit)
                for variant in self._unit_variants(self._unit_words(name))
            ]
            for unit in units
        }
        for test in tiers:
            found = units.filtered(lambda unit: any(test(words) for words in names[unit.id]))
            if found:
                return found
        return units.browse()

    @api.model
    def _split_unit_company(self, units, words):
        """("Phòng Nghiệp vụ Kiến Việt") -> units of that company, name without it."""
        for company in units.company_id:
            name = self._unit_words(company.name)
            core = name[2:] if name[:2] == ["cong", "ty"] else name
            for needle in (name, core):
                size = len(needle)
                if not size or len(words) <= size or words[-size:] != needle:
                    continue
                return units.filtered(lambda unit: unit.company_id == company), words[:-size]
        return units, words

    @api.model
    def _units_with_shifts(self, units):
        Attendance = self.env["hr.attendance"].sudo()
        return units.filtered(
            lambda unit: Attendance.search_count(
                [
                    "|",
                    "|",
                    ("validating_department_id", "child_of", unit.id),
                    ("in_department_id", "child_of", unit.id),
                    ("out_department_id", "child_of", unit.id),
                ],
                limit=1,
            )
        )

    @api.model
    def _find_units(self, env, yard, employee=None, for_write=False):
        """(chosen, same_name_units). Raises 400 with choices, or 403.

        The employee's own department breaks a tie. A read may also drop units
        that never had a shift, because the reply says so; a write asks.
        """
        units = self._visible_units(env)
        words = self._unit_words(yard)
        if not words:
            raise BridgeHttpError(400, "invalid_input", "yard is required.")
        labels = self._unit_labels(units)
        by_label = units.filtered(lambda unit: labels[unit.id] == str(yard).strip())
        if len(by_label) == 1 and "(" in labels[by_label.id]:
            return by_label, units.browse()

        def match(kind):
            # A name that is itself "... Thanh Niên" wins over reading it as a company.
            found = self._match_units(units, self._unit_match_tiers(words)[kind])
            if found:
                return found
            pool, rest = self._split_unit_company(units, words)
            if rest == words:
                return found
            return self._match_units(pool, self._unit_match_tiers(rest)[kind])

        found = match("exact")
        if not found:
            hidden = (
                env["hr.department"]
                .sudo()
                .search(
                    [
                        ("company_id", "in", list(env.companies.ids) + [False]),
                        ("id", "not in", units.ids),
                    ]
                )
            )
            if self._match_units(hidden, self._unit_match_tiers(words)["exact"]):
                raise BridgeHttpError(403, "forbidden", "Bãi ngoài quyền của user.")
            found = match("loose")
        if not found:
            raise BridgeHttpError(
                400,
                "unit_not_found",
                f"Không tìm thấy bãi hoặc phòng ban «{str(yard).strip()}».",
            )
        chosen = found
        if len(chosen) > 1 and employee:
            home = employee.sudo().department_id
            chosen = chosen.filtered(lambda unit: unit == home) or chosen
        if len(chosen) > 1 and not for_write:
            # An unused twin (same name in another company) must not hide the
            # real lot, and must not make every question ambiguous.
            chosen = self._units_with_shifts(chosen) or chosen
        if len(chosen) > 1:
            options = [labels[unit.id] for unit in chosen[:MAX_UNIT_OPTIONS]]
            raise BridgeHttpError(
                400,
                "unit_ambiguous",
                f"Có nhiều bãi hoặc phòng ban khớp «{str(yard).strip()}»: "
                f"{'; '.join(options)}. Cần chọn một.",
                {"options": options, "more": len(chosen) > MAX_UNIT_OPTIONS},
            )
        return chosen, found - chosen

    @api.model
    def _department(self, env, yard, employee=None, for_write=False):
        if not yard or not str(yard).strip():
            return env["hr.department"].browse()
        department, _others = self._find_units(env, yard, employee, for_write)
        return department

    @api.model
    def _unit_payload(self, env, department, yard, employee=None):
        """Which unit was read, and which same-name units were passed over."""
        labels = self._unit_labels(self._visible_units(env))
        _chosen, others = self._find_units(env, yard, employee)
        label = labels.get(department.id) or department.sudo().name or ""
        return {
            "label": label,
            "workplace": department.sudo().attendance_location_id.name or "",
            "skipped_without_shifts": [
                labels[unit.id]
                for unit in others[:MAX_UNIT_OPTIONS]
                if labels[unit.id] != label
            ],
        }

    # -- endpoint -------------------------------------------------------
    @api.model
    def lookup_units(self, args):
        """Lots and departments this user may choose; with q, the one it means."""
        units = self._visible_units(self.env)
        labels = self._unit_labels(units)
        rows = []
        for unit in units:
            label = labels[unit.id]
            rows.append(
                {
                    "label": label,
                    "company": unit.company_id.name or "",
                    "other_names": [
                        name for name in self._unit_names(unit) if name != unit.name
                    ],
                }
            )
        payload = {"units": rows}
        query = (args.get("q") or "").strip()
        if query:
            department, _others = self._find_units(self.env, query)
            payload["match"] = self._unit_payload(self.env, department, query)
        return payload
