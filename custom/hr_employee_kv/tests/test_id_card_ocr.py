# -*- coding: utf-8 -*-

from datetime import date
from pathlib import Path
from unittest.mock import patch

from odoo.tests.common import TransactionCase, tagged

from odoo.addons.hr_employee_kv.models.id_card_ocr import (
    inspect_id_card,
    inspect_id_card_front,
    merge_card_reads,
    parse_cccd_text,
)

SAMPLE_TEXT = """
CAN CƯỚC CONG DÂN
so: 079203042389
Họ và tên / Full name:
TRỊNH HOÀNG MINH
Ngày sinh / Date of birth: 30/12/2003
Giới tinh / Sex: Nam Quốc tich/ Nationality: Viet Nam
Quê quán / Place of origin: Dưỡng Điểm, Châu Thành, Tiền Giang
residences 14/21 Bửu Đinh
Phường 5, Quận 6, TP. Hồ Chí Minh
"""

NEW_CHIP_TEXT = """
CĂN CƯỚC
Số định danh cá nhân / Personal identification number:
022210004070
Họ, chữ đệm và tên khai sinh / Full name:
VƯƠNG THANH PHONG
Ngày, tháng, năm sinh / Date of birth: 06/11/2010
Giới tính / Sex: Nam
"""

VNEID_TEXT = """
Số định danh cá nhân / Personal identification number:
022208005465
Họ, chữ đệm và tên / Full name:
ĐÀO BÁ KỲ
Ngày, tháng, năm sinh / Date of birth: 09/02/2008
Giới tính / Sex: Nam
"""

PROJECT_STORE = Path("/cursor/stores/bc-f0de9fc4-b979-431f-bfdb-f08c6f1b4237/media")


@tagged("post_install", "-at_install")
class TestIdCardOcr(TransactionCase):
    def test_parse_printed_front(self):
        values = parse_cccd_text(SAMPLE_TEXT)
        self.assertEqual(values["identification_id"], "079203042389")
        self.assertEqual(values["name"], "TRỊNH HOÀNG MINH")
        self.assertEqual(values["birthday"], date(2003, 12, 30))
        self.assertEqual(values["gender"], "male")
        self.assertIn("Phường 5", values["emp_permanent_address"])
        self.assertIn("Quận 6", values["emp_permanent_address"])
        self.assertEqual(values["emp_place_of_origin"], "Dưỡng Điểm, Châu Thành, Tiền Giang")
        self.assertEqual(values["emp_temporary_address"], values["emp_permanent_address"])
        self.assertEqual(values["identification_by"], "Cục Cảnh Sát")
        self.assertNotIn("identification_date", values)
        self.assertNotIn("Dưỡng", values["emp_permanent_address"])

    def test_qr_keeps_its_fields_and_takes_origin_from_ocr(self):
        qr_values = {
            "identification_id": "079203042389",
            "name": "Trịnh Hoàng Minh",
            "birthday": date(2003, 12, 30),
            "gender": "male",
            "emp_permanent_address": "14/21 Bửu Đình, Phường 5, Quận 6, TP. Hồ Chí Minh",
            "identification_date": date(2023, 5, 22),
        }
        values = merge_card_reads(qr_values, SAMPLE_TEXT)
        self.assertEqual(values["emp_permanent_address"], qr_values["emp_permanent_address"])
        self.assertEqual(values["identification_date"], date(2023, 5, 22))
        self.assertEqual(values["emp_place_of_origin"], "Dưỡng Điểm, Châu Thành, Tiền Giang")
        self.assertEqual(values["emp_temporary_address"], values["emp_permanent_address"])
        self.assertEqual(values["identification_by"], "Cục Cảnh Sát")
        ocr_only = merge_card_reads({}, SAMPLE_TEXT)
        self.assertIn("14/21", ocr_only["emp_permanent_address"])
        self.assertEqual(ocr_only["emp_temporary_address"], ocr_only["emp_permanent_address"])
        self.assertEqual(ocr_only["identification_by"], "Cục Cảnh Sát")
        self.assertEqual(ocr_only["emp_place_of_origin"], "Dưỡng Điểm, Châu Thành, Tiền Giang")

    def test_parse_requires_id_and_birth_date(self):
        self.assertEqual(parse_cccd_text("Họ và tên\nNGUYEN VAN A"), {})
        self.assertEqual(parse_cccd_text("079203042389"), {})

    def test_parse_new_chip_labels(self):
        values = parse_cccd_text(NEW_CHIP_TEXT)
        self.assertEqual(values["identification_id"], "022210004070")
        self.assertEqual(values["name"], "VƯƠNG THANH PHONG")
        self.assertEqual(values["birthday"], date(2010, 11, 6))
        self.assertEqual(values["gender"], "male")

    def test_parse_vneid_label_layout(self):
        values = parse_cccd_text(VNEID_TEXT)
        self.assertEqual(values["identification_id"], "022208005465")
        self.assertEqual(values["name"], "ĐÀO BÁ KỲ")
        self.assertEqual(values["birthday"], date(2008, 2, 9))

    def test_identification_id_ocr_spacing(self):
        messy = "Số định danh\n0222 1000 4070\nNgày sinh 06/11/2010"
        values = parse_cccd_text(messy)
        self.assertEqual(values["identification_id"], "022210004070")
        self.assertEqual(values["birthday"], date(2010, 11, 6))

    def test_project_store_sample_photos_ocr(self):
        samples = (
            (
                PROJECT_STORE / "50636261-c8dc-4ec1-9767-44e72fd7b83d.jpg",
                "022210004070",
                date(2010, 11, 6),
            ),
            (
                PROJECT_STORE / "c5b080dd-e4f7-4022-a7db-6cf11c3c5c78.jpg",
                "022208005465",
                date(2008, 2, 9),
            ),
        )
        if not all(path.is_file() for path, *_ in samples):
            self.skipTest("project store CCCD samples are not mounted")
        try:
            import pytesseract  # noqa: F401
        except ImportError:
            self.skipTest("pytesseract is not installed")
        for path, expected_id, expected_birthday in samples:
            values, status = inspect_id_card_front(path.read_bytes())
            self.assertEqual(status, "ocr", path.name)
            self.assertEqual(values["identification_id"], expected_id)
            self.assertEqual(values["birthday"], expected_birthday)

    def test_sample_photo_reads_printed_fields(self):
        path = Path(__file__).resolve().parents[1] / "id_cards_samples" / "cccd.jpg"
        if not path.is_file():
            self.skipTest("sample card is not in the module")
        values, status = inspect_id_card_front(path.read_bytes())
        self.assertIn(status, ("qr", "ocr"))
        self.assertEqual(values["identification_id"], "079203042389")
        self.assertIn("MINH", values["name"])
        self.assertEqual(values["birthday"], date(2003, 12, 30))
        self.assertEqual(values["gender"], "male")
        self.assertIn("Quận 6", values["emp_permanent_address"])

    def test_qr_on_back_fills_fields(self):
        qr_values = {
            "identification_id": "079203042389",
            "name": "Trịnh Hoàng Minh",
            "birthday": date(2003, 12, 30),
            "gender": "male",
            "emp_permanent_address": "14/21 Bửu Đình, Phường 5, Quận 6, TP. Hồ Chí Minh",
            "identification_date": date(2023, 5, 22),
        }

        def decode_qr(raw):
            return dict(qr_values) if raw == b"BACK" else {}

        with patch(
            "odoo.addons.hr_employee_kv.models.id_card_qr.decode_id_card_front",
            side_effect=decode_qr,
        ), patch(
            "odoo.addons.hr_employee_kv.models.id_card_ocr._read_text",
            return_value=(SAMPLE_TEXT, "ok"),
        ):
            values, status = inspect_id_card(b"FRONT", b"BACK", prefer="back")
        self.assertEqual(status, "qr")
        self.assertEqual(values["identification_id"], "079203042389")
        self.assertEqual(values["identification_date"], date(2023, 5, 22))
        self.assertEqual(values["emp_place_of_origin"], "Dưỡng Điểm, Châu Thành, Tiền Giang")

    def test_qr_fail_then_ocr_fills_fields(self):
        with patch(
            "odoo.addons.hr_employee_kv.models.id_card_qr.decode_id_card_front",
            return_value={},
        ), patch(
            "odoo.addons.hr_employee_kv.models.id_card_ocr._read_text",
            return_value=(SAMPLE_TEXT, "ok"),
        ):
            values, status = inspect_id_card(b"FRONT", b"BACK")
        self.assertEqual(status, "ocr")
        self.assertEqual(values["identification_id"], "079203042389")
        self.assertEqual(values["birthday"], date(2003, 12, 30))

    def test_qr_fail_ocr_runs_on_both_sides(self):
        seen = []

        def read_side(raw):
            seen.append(raw)
            if raw == b"FRONT":
                return ("", "not_found 100x100")
            if raw == b"BACK":
                return (SAMPLE_TEXT, "ok")
            return ("", "unreadable")

        with patch(
            "odoo.addons.hr_employee_kv.models.id_card_qr.decode_id_card_front",
            return_value={},
        ), patch(
            "odoo.addons.hr_employee_kv.models.id_card_ocr._read_text",
            side_effect=read_side,
        ):
            values, status = inspect_id_card(b"FRONT", b"BACK")
        self.assertEqual(seen, [b"FRONT", b"BACK"])
        self.assertEqual(status, "ocr")
        self.assertEqual(values["identification_id"], "079203042389")
