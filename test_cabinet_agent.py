import copy
import io
import json
from pathlib import Path
import subprocess
import sys
import unittest
from cabinet_agent import SnapshotAdapter, assess, ask_ollama, validate_priority

HERE = Path(__file__).resolve().parent
DATA = json.loads((HERE / "demo_snapshot.json").read_text())
def check(data, order):
    return assess(SnapshotAdapter(data), order)
def codes(result):
    return {e["code"] for e in result["evidence"]}

class HarnessTests(unittest.TestCase):
    def test_five_examples(self):
        cases = [("SO-100","NO_FLAG",set()), ("SO-101","AT_RISK",{"MATERIAL_SHORT"}),
            ("SO-102","AT_RISK",{"OPERATION_LATE"}), ("SO-103","AT_RISK",{"QUALITY_HOLD"}),
            ("SO-104","NEEDS_DATA",{"DATA_GAP"})]
        for order, status, rule_codes in cases:
            with self.subTest(order=order):
                result=check(DATA, order)
                self.assertEqual((result["status"],codes(result)), (status,rule_codes))
                self.assertEqual(len(result["trace"]),5)
    def test_pack_cutoff_matters_even_before_ship_date(self):
        d=copy.deepcopy(DATA)
        d["orders"]["SO-100"]["operations"][1]["planned_finish"]="2026-12-11"
        self.assertIn("OPERATION_LATE", codes(check(d,"SO-100")))
    def test_component_arriving_later_not_counted_as_in_time(self):
        d=copy.deepcopy(DATA)
        d["orders"]["SO-100"]["materials"][0]["allocation_as_of_need_by"]="2026-12-09"
        self.assertEqual(check(d,"SO-100")["status"],"NEEDS_DATA")
    def test_known_risk_survives_data_gap(self):
        d=copy.deepcopy(DATA)
        del d["orders"]["SO-101"]["holds"]
        result=check(d,"SO-101")
        self.assertEqual(result["status"],"AT_RISK")
        self.assertEqual(codes(result),{"DATA_GAP","MATERIAL_SHORT"})
    def test_past_promise(self):
        d=copy.deepcopy(DATA); d["as_of"]="2026-12-12"
        self.assertIn("PAST_PROMISE",codes(check(d,"SO-100")))
    def test_open_operation_overdue(self):
        d=copy.deepcopy(DATA); d["as_of"]="2026-12-09"
        self.assertIn("OPERATION_OVERDUE",codes(check(d,"SO-100")))
    def test_late_shipment(self):
        d=copy.deepcopy(DATA)
        d["orders"]["SO-100"]["shipment"]["planned_ship"]="2026-12-12"
        self.assertIn("SHIP_PLAN_LATE",codes(check(d,"SO-100")))
    def test_read_only(self):
        base=copy.deepcopy(DATA)
        check(base,"SO-101")
        self.assertEqual(base, DATA)
    def test_reject_bad_model_suggestions(self):
        for value in ({"priorities":["R1","R3"]},{"priorities":["R1","R1"]},
                      {"priorities":["R2"]},{"priorities":["R1","R2"],"action":"write"}):
            with self.subTest(value=value), self.assertRaises(ValueError):
                validate_priority(value,{"R1","R2"})
    def test_mock_model_contract(self):
        class LocalMock:
            def open(self,request,timeout):
                self.request=request
                return io.BytesIO(json.dumps({"message":{"content":json.dumps({"priorities":["R2","R1"]})}}).encode())
        m=LocalMock()
        self.assertEqual(ask_ollama("demo",[check(DATA,"SO-101"),check(DATA,"SO-103")],m),["SO-103","SO-101"])
        self.assertEqual(m.request.full_url,"http://127.0.0.1:11434/api/chat")
        self.assertNotIn("SO-101", m.request.data.decode())
    def test_cli(self):
        proc=subprocess.run([sys.executable, str(HERE/"cabinet_agent.py"), "--order", "SO-101", "--json"],
                            capture_output=True,text=True,check=True)
        self.assertEqual(json.loads(proc.stdout)["results"][0]["status"],"AT_RISK")

if __name__ == "__main__":
    unittest.main()
