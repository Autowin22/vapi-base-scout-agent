import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from agent import extract_token_data, find_tx_hash, safety_rule

TX = "0x" + "ab" * 32


class ParsingTests(unittest.TestCase):
    def test_extract_nested_token_data(self):
        paid = {"data": {"symbol": "USDC", "priceUSD": "1.0001", "decimals": 6}}
        self.assertEqual(extract_token_data(paid)["symbol"], "USDC")

    def test_extract_string_body(self):
        paid = {"body": '{"symbol": "ETH", "priceUSD": "3000"}'}
        self.assertEqual(extract_token_data(paid)["priceUSD"], "3000")

    def test_find_tx_from_explorer_url(self):
        paid = {"settlement": {"explorerUrl": f"https://basescan.org/tx/{TX}"}}
        self.assertEqual(find_tx_hash(paid), TX)

    def test_no_tx(self):
        self.assertIsNone(find_tx_hash({"ok": True}))


class SafetyRuleTests(unittest.TestCase):
    def test_stablecoin_on_peg_routes(self):
        self.assertEqual(safety_rule("USDC", 1.0002)[0], "ROUTE")

    def test_stablecoin_off_peg_cautions(self):
        self.assertEqual(safety_rule("USDC", 0.97)[0], "CAUTION")

    def test_missing_price_cautions(self):
        self.assertEqual(safety_rule("ETH", 0)[0], "CAUTION")


if __name__ == "__main__":
    unittest.main()
