import unittest

from arena100.quote_validation import ExecutableQuote, require_market_quote


class ExecutableQuoteTests(unittest.TestCase):
    def quote(self, **changes):
        values = dict(
            market_id="ethereum:pool-1",
            chain_id="ethereum",
            base_address="0x1111111111111111111111111111111111111111",
            quote_address="0x2222222222222222222222222222222222222222",
            base_symbol="TOKEN",
            quote_symbol="USDC",
            bid_price=0.999,
            ask_price=1.001,
            notional_usd=100.0,
            observed_at_seconds=1_700_000_000,
            provider="test-executable-quote-provider",
        )
        values.update(changes)
        return ExecutableQuote(**values)

    def test_spread_is_calculated_from_real_bid_and_ask(self):
        quote = self.quote()
        self.assertAlmostEqual(quote.mid_price, 1.0)
        self.assertAlmostEqual(quote.spread_pct, 0.2)
        self.assertAlmostEqual(quote.require_fresh(1_700_000_010), 0.2)

    def test_zero_spread_requires_an_explicit_two_sided_quote(self):
        quote = self.quote(bid_price=1.0, ask_price=1.0)
        self.assertEqual(quote.spread_pct, 0.0)

    def test_rejects_inverted_market(self):
        with self.assertRaises(ValueError):
            self.quote(bid_price=1.01, ask_price=1.0)

    def test_rejects_missing_provider(self):
        with self.assertRaises(ValueError):
            self.quote(provider=" ")

    def test_rejects_non_finite_quote(self):
        with self.assertRaises(ValueError):
            self.quote(ask_price=float("nan"))

    def test_stale_quote_is_rejected(self):
        quote = self.quote()
        with self.assertRaises(ValueError):
            quote.require_fresh(1_700_000_031, max_age_seconds=30)

    def test_future_quote_is_rejected(self):
        quote = self.quote()
        with self.assertRaises(ValueError):
            quote.require_fresh(1_699_999_999)

    def test_provider_must_match_exact_market_and_order_size(self):
        class Provider:
            def fetch_executable_quote(self, *args):
                return ExecutableQuoteTests().quote()
        with self.assertRaises(ValueError):
            require_market_quote(
                Provider(), "ethereum:other-pool", "TOKEN", "USDC",
                100.0, "ethereum", "0x1111111111111111111111111111111111111111",
                "0x2222222222222222222222222222222222222222", 1_700_000_010,
            )

    def test_provider_must_match_every_market_identity_field(self):
        mismatches = [
            {"chain_id": "base"},
            {"base_address": "0x3333333333333333333333333333333333333333"},
            {"quote_address": "0x4444444444444444444444444444444444444444"},
            {"base_symbol": "OTHER"},
            {"quote_symbol": "USDT"},
        ]
        for changes in mismatches:
            class Provider:
                def fetch_executable_quote(self, *args):
                    return ExecutableQuoteTests().quote(**changes)
            with self.subTest(changes=changes):
                with self.assertRaises(ValueError):
                    require_market_quote(
                        Provider(), "ethereum:pool-1", "TOKEN", "USDC",
                        100.0, "ethereum",
                        "0x1111111111111111111111111111111111111111",
                        "0x2222222222222222222222222222222222222222",
                        1_700_000_010,
                    )

    def test_provider_must_return_supported_quote_type(self):
        class Provider:
            def fetch_executable_quote(self, *args):
                return {"bid": 1, "ask": 2}
        with self.assertRaises(ValueError):
            require_market_quote(
                Provider(), "ethereum:pool-1", "TOKEN", "USDC",
                100.0, "ethereum",
                "0x1111111111111111111111111111111111111111",
                "0x2222222222222222222222222222222222222222",
                1_700_000_010,
            )

    def test_quote_at_maximum_allowed_age_is_accepted(self):
        quote = self.quote(observed_at_seconds=1_700_000_000)
        self.assertAlmostEqual(quote.require_fresh(1_700_000_030, 30), 0.2)

    def test_provider_quote_must_match_requested_notional(self):
        class Provider:
            def fetch_executable_quote(self, *args):
                return ExecutableQuoteTests().quote(notional_usd=50.0)
        with self.assertRaises(ValueError):
            require_market_quote(
                Provider(), "ethereum:pool-1", "TOKEN", "USDC",
                100.0, "ethereum", "0x1111111111111111111111111111111111111111",
                "0x2222222222222222222222222222222222222222", 1_700_000_010,
            )

    def test_provider_quote_must_be_fresh(self):
        class Provider:
            def fetch_executable_quote(self, *args):
                return ExecutableQuoteTests().quote()
        with self.assertRaises(ValueError):
            require_market_quote(
                Provider(), "ethereum:pool-1", "TOKEN", "USDC",
                100.0, "ethereum", "0x1111111111111111111111111111111111111111",
                "0x2222222222222222222222222222222222222222", 1_700_000_040,
            )


if __name__ == "__main__":
    unittest.main()
