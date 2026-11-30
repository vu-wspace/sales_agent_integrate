# Test tool giỏ hàng với catalog giả (không gọi back-end, không gọi LLM).
# Chạy trong image agent (có đủ thư viện), mã nguồn mount vào thay bản trong image:
#   docker compose build agent
#   docker run --rm --env-file .env -v "$PWD/agent:/app/src/phone_sales" <project>-agent \
#     python -m unittest phone_sales.test_tools -v
import unittest
from unittest import mock

from phone_sales import tools

PHONE = {'product_id': 'p1', 'name': 'iPhone 16', 'brand': 'Apple', 'category': 'phone', 'description': '',
         'attributes': {}}
VARIANT = {'variant_id': 'v1', 'product_id': 'p1', 'color': 'Đen', 'storage': '128GB', 'price': 20_000_000,
           'stock': 50}
CATALOG = ({'p1': PHONE}, {'p1': [VARIANT]}, [])


class AddToCartLimitTests(unittest.TestCase):
    def add(self, quantity, cart=()):
        with mock.patch.object(tools, '_catalog', return_value=CATALOG):
            command = tools.add_to_cart.func(product='iPhone 16', state={'cart': list(cart), 'messages': []},
                                             tool_call_id='t', quantity=quantity)
        return command.update['messages'][0].content, command.update.get('cart')

    def test_adds_up_to_twenty(self):
        text, change = self.add(20)
        self.assertEqual(change['add']['quantity'], 20)
        self.assertIn('Đã thêm 20', text)

    def test_refuses_more_than_twenty_even_when_in_stock(self):
        # Back-end (website and chat orders) rejects more than 20 per variant: the agent must not promise it
        text, change = self.add(21)
        self.assertIsNone(change)
        self.assertIn('tối đa 20', text)

    def test_counts_units_already_in_the_cart(self):
        in_cart = [{'variant_id': 'v1', 'name': 'iPhone 16', 'category': 'phone', 'price': 20_000_000, 'quantity': 15}]
        text, change = self.add(6, in_cart)
        self.assertIsNone(change)
        self.assertIn('giỏ đang có 15', text)


if __name__ == '__main__':
    unittest.main()
