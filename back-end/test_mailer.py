import unittest

from mailer import render_confirmation, vnd


class RenderConfirmationTest(unittest.TestCase):
    order = {
        "order_id": "abc", "name": "<script>alert(1)</script>", "address": "1 \"Lê Lợi\" & Q1",
        "items": [
            {"name": "iPhone <b>16</b>", "qty": 2, "unit_price": 1_000_000},
            {"name": "Ốp lưng", "qty": 1, "unit_price": 150_000},
        ],
        "subtotal": 2_150_000, "discount": 100_000, "total": 2_050_000, "promo": "<SALE>",
        "fulfillment": "Giao hàng tận nơi", "payment": "COD", "note": "Cảm ơn.",
    }

    def test_escapes_user_data(self):
        _, html = render_confirmation(self.order)
        self.assertNotIn("<script>", html)
        self.assertNotIn("<b>16</b>", html)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", html)
        self.assertIn("1 &quot;Lê Lợi&quot; &amp; Q1", html)
        self.assertIn("(&lt;SALE&gt;)", html)

    def test_amounts(self):
        subject, html = render_confirmation(self.order)
        self.assertEqual(subject, "Xác nhận đơn hàng #abc")
        self.assertEqual(vnd(2_050_000), "2.050.000 ₫")
        self.assertIn("2.000.000 ₫", html)  # line total = unit_price * qty
        self.assertIn("-100.000 ₫", html)
        self.assertIn(">2.050.000 ₫</td></tr>\n  </table>", html)

    def test_no_discount_rows_without_discount(self):
        _, html = render_confirmation({**self.order, "discount": 0, "subtotal": 2_050_000})
        self.assertNotIn("Giảm giá", html)
        self.assertNotIn("Tạm tính", html)


if __name__ == "__main__":
    unittest.main()
