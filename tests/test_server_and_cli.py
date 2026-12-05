import io
import json
import threading
import unittest
import urllib.request
from pathlib import Path

from bond_engine.cli import run_end_to_end
from bond_engine.server import app, create_server, evaluate_api_payload


class TestServerAndCustomCLI(unittest.TestCase):
    def test_custom_payload_and_http_api(self) -> None:
        srv = create_server("127.0.0.1", 0)
        port = srv.server_address[1]
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()
        try:
            # Verify Web UI HTML loads
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/") as resp:
                self.assertEqual(resp.status, 200)
                html = resp.read().decode("utf-8")
                self.assertIn("Bond Pricing", html)

            # Verify custom POST /api/price with non-sample bond
            payload = {
                "valuation_date": "2026-12-04",
                "curve_points": [
                    {"tenor_years": "1.0", "zero_rate": "0.06"},
                    {"tenor_years": "5.0", "zero_rate": "0.07"},
                ],
                "credit_spread": "0.01",
                "bond": {
                    "bond_id": "USER_TEST_1",
                    "bond_type": "FIXED",
                    "issue_date": "2026-06-01",
                    "maturity_date": "2029-06-01",
                    "face_value": "100",
                    "coupon_rate": "0.09",
                    "frequency": 2,
                    "day_count": "30/360_US",
                },
                "demand": {
                    "model_type": "ISOELASTIC",
                    "target_supply": "600",
                    "reference_price": "100",
                    "reference_quantity": "500",
                    "elasticity": "-2.0",
                },
            }
            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/price",
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req) as resp:
                self.assertEqual(resp.status, 200)
                body = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(body["pricing"]["bond_id"], "USER_TEST_1")
                self.assertEqual(len(body["cashflows"]), 6)
                self.assertIsNotNone(body["clearing"]["clearing_clean_price"])
        finally:
            srv.shutdown()
            srv.server_close()

    def test_end_to_end_reads_external_elasticity_json(self) -> None:
        root = Path(__file__).resolve().parent.parent
        out = run_end_to_end(
            root / "sample_data" / "market_data.json",
            root / "sample_data" / "bonds_portfolio.json",
            root / "sample_data" / "elasticity.json",
            bench_count=50,
            workers=1,
        )
        self.assertIn("isoelastic_demand", out["elasticity_clearing"])
        self.assertIn("institutional_order_book", out["elasticity_clearing"])

    def test_direct_custom_zcb_payload(self) -> None:
        out = evaluate_api_payload(
            {
                "valuation_date": "2026-12-04",
                "bond": {
                    "bond_id": "CUSTOM_ZCB",
                    "bond_type": "ZERO_COUPON",
                    "issue_date": "2026-12-04",
                    "maturity_date": "2030-12-04",
                    "face_value": "100",
                    "coupon_rate": "0",
                    "frequency": 0,
                    "day_count": "ACT/365F",
                    "settlement_days": 0,
                },
                "flat_yield": "0.08",
            }
        )
        self.assertEqual(out["pricing"]["accrued_interest"], "0.00000000")
        self.assertEqual(out["pricing"]["ytm_pct"], "8.0000")

    def test_extreme_credit_spread_zspread_adaptive_bracketing(self) -> None:
        out = evaluate_api_payload(
            {
                "valuation_date": "2026-12-04",
                "curve_points": [
                    {"tenor_years": "1.0", "zero_rate": "0.066"},
                    {"tenor_years": "10.0", "zero_rate": "0.073"},
                ],
                "credit_spread": "1.01",
                "bond": {
                    "bond_id": "EXTREME_SPREAD",
                    "bond_type": "FIXED",
                    "issue_date": "2026-01-15",
                    "maturity_date": "2031-01-15",
                    "face_value": "100",
                    "coupon_rate": "0.085",
                    "frequency": 2,
                    "day_count": "30/360_US",
                    "business_day_convention": "UNADJUSTED",
                    "settlement_days": 3,
                },
                "demand": {
                    "model_type": "ISOELASTIC",
                    "target_supply": "525",
                    "reference_price": "100",
                    "reference_quantity": "100",
                    "elasticity": "-2.5",
                },
            }
        )
        self.assertIsNotNone(out["clearing"]["clearing_clean_price"])
        self.assertGreater(float(out["clearing"]["clearing_ytm_pct"]), 20.0)

    def test_wsgi_app_entrypoint_routes(self) -> None:
        statuses = []

        def _start(status, headers):
            statuses.append(status)

        body = b"".join(app({"REQUEST_METHOD": "GET", "PATH_INFO": "/"}, _start))
        self.assertEqual(statuses[-1], "200 OK")
        self.assertIn(b"Yubi", body)

        req_json = json.dumps(
            {
                "valuation_date": "2026-12-04",
                "bond": {
                    "bond_id": "WSGI_TEST",
                    "issue_date": "2026-01-15",
                    "maturity_date": "2029-01-15",
                    "coupon_rate": "0.08",
                    "frequency": 2,
                },
            }
        ).encode("utf-8")
        resp_bytes = b"".join(
            app(
                {
                    "REQUEST_METHOD": "POST",
                    "PATH_INFO": "/api/price",
                    "CONTENT_LENGTH": str(len(req_json)),
                    "wsgi.input": io.BytesIO(req_json),
                },
                _start,
            )
        )
        self.assertEqual(statuses[-1], "200 OK")
        parsed = json.loads(resp_bytes.decode("utf-8"))
        self.assertEqual(parsed["pricing"]["bond_id"], "WSGI_TEST")


if __name__ == "__main__":
    unittest.main()
