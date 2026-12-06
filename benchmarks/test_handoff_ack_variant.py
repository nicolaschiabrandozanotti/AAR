import sys, os, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import impl_metrics as m

def ev(ack):
    return [{"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t1", "content": ack}]}},
            {"type": "system", "subtype": "task_notification", "tool_use_id": "t1", "handback_report": {"text": "status: PASS\n" + "x" * 100}}]

class T(unittest.TestCase):
    def test_delivered_ack_is_async(self):
        h = m.handoffs(ev("  This agent's report was delivered to you as a message ..."), [{"tool_use_id": "t1", "subagent_type": "aar:implementer"}])
        self.assertEqual((h[0]["mode"], h[0]["report_chars"]), ("async", 113))
    def test_launched_ack_is_async(self):
        h = m.handoffs(ev("Async agent launched successfully."), [{"tool_use_id": "t1", "subagent_type": "aar:scout"}])
        self.assertEqual(h[0]["mode"], "async")
    def test_sync_without_report(self):
        e = ev("status: PASS done")[:1]
        h = m.handoffs(e, [{"tool_use_id": "t1", "subagent_type": "aar:scout"}])
        self.assertEqual((h[0]["mode"], h[0]["report_chars"]), ("sync", 17))

if __name__ == "__main__":
    unittest.main()
