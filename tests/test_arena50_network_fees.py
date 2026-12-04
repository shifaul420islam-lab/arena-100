import unittest
from decimal import Decimal
from types import SimpleNamespace

from arena50.network_fees import (
    NetworkFeeEstimateError,
    estimate_network_fee_usd,
    estimate_quote_side_fee_usd,
)


class NetworkFeeEstimateTests(unittest.TestCase):
    def test_converts_gas_units_wei_and_native_usd(self):
        fee = estimate_network_fee_usd(
            "21000", "20000000000", "3000", 100, 120,
        )
        self.assertEqual(fee, Decimal("1.26000000"))

    def test_rejects_missing_malformed_or_nonpositive_inputs(self):
        for values in [
            (None, "1", "1"), ("1", None, "1"), ("1", "1", None),
            ("NaN", "1", "1"), ("1", "0", "1"), ("1", "1", "-1"),
        ]:
            with self.subTest(values=values), self.assertRaises(NetworkFeeEstimateError):
                estimate_network_fee_usd(*values, 100, 100)

    def test_rejects_stale_and_future_price_timestamps(self):
        with self.assertRaisesRegex(NetworkFeeEstimateError, "stale"):
            estimate_network_fee_usd("21000", "1", "1", 79, 100, 20)
        with self.assertRaisesRegex(NetworkFeeEstimateError, "future"):
            estimate_network_fee_usd("21000", "1", "1", 101, 100, 20)

    def test_uses_ask_gas_for_buy_and_bid_gas_for_sell(self):
        quote = SimpleNamespace(route_diagnostics={
            "ask": {"gas": "100000"},
            "bid": {"gas": "150000"},
        })
        buy = estimate_quote_side_fee_usd(
            quote, "buy", "1000000000", "2000", 100, 100,
        )
        sell = estimate_quote_side_fee_usd(
            quote, "sell", "1000000000", "2000", 100, 100,
        )
        self.assertEqual(buy, Decimal("0.20000000"))
        self.assertEqual(sell, Decimal("0.30000000"))

    def test_missing_route_gas_fails_closed(self):
        quote = SimpleNamespace(route_diagnostics={"ask": {}, "bid": {"gas": "1"}})
        with self.assertRaisesRegex(NetworkFeeEstimateError, "no buy route gas"):
            estimate_quote_side_fee_usd(
                quote, "buy", "1", "1", 100, 100,
            )

    def test_rejects_unknown_side(self):
        quote = SimpleNamespace(route_diagnostics={"ask": {"gas": "1"}})
        with self.assertRaisesRegex(NetworkFeeEstimateError, "Side"):
            estimate_quote_side_fee_usd(quote, "entry", "1", "1", 100, 100)


    def test_tiny_positive_network_cost_is_rounded_up_not_zero(self):
        fee = estimate_network_fee_usd("1", "1", "1", 100, 100)
        self.assertEqual(fee, Decimal("0.00000001"))


if __name__ == "__main__":
    unittest.main()
