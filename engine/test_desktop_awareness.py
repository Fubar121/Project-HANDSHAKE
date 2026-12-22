"""HS-032: synthetic semantic observation tests; no real desktop capture."""
import unittest
from unittest.mock import Mock
from desktop_controls_worker import build_response, validate_response
from desktop_awareness import observe

BOUNDS=(100,200,500,400)
TARGET=(10,20,"private-demo-path","demo.exe",BOUNDS)

def row(**extra):
    data={"pid":20,"type":50000,"password":False,"offscreen":False,
          "bounds":[110,210,150,250],"enabled":True,"label":"OK"}
    data.update(extra)
    return data

class ControlsTests(unittest.TestCase):
    def test_filters_and_no_values(self):
        records=[row(),row(pid=21),row(password=True),row(offscreen=True),
                 row(type=50004,label="private text"),row(bounds=[0,0,10,10]),
                 row(label="Cancel",bounds=[200,220,240,250],value="private")]
        data=build_response(records,20,BOUNDS)
        self.assertEqual([x["label"] for x in data["controls"]],["OK","Cancel"])
        self.assertTrue(all("value" not in x for x in data["controls"]))
        self.assertEqual(validate_response(data,BOUNDS),data)

    def test_bounds_and_count(self):
        data=build_response([row(label="Button "+str(i)) for i in range(70)],20,BOUNDS)
        self.assertEqual(len(data["controls"]),64)
        self.assertTrue(data["truncated"])
        with self.assertRaises(RuntimeError): build_response([row()]*513,20,BOUNDS)

    def test_tamper_rejected(self):
        data=build_response([row()],20,BOUNDS)
        data["controls"][0]["label"]="Modified"
        with self.assertRaises(RuntimeError): validate_response(data,BOUNDS)

    def test_local_approval_and_observation(self):
        approve=Mock()
        collect=Mock(return_value=build_response([row()],20,BOUNDS))
        result=observe(lambda:TARGET,approve,lambda:False,collect,Mock(),delay=0)
        approve.assert_called_once()
        self.assertIn("demo.exe",approve.call_args.args[0])
        self.assertTrue(result["read_only"])
        self.assertTrue(result["labels_untrusted"])
        self.assertFalse(result["control_ids_actionable"])
        self.assertNotIn("private-demo-path",str(result))

    def test_denial_no_collection(self):
        collect=Mock()
        approve=Mock(side_effect=RuntimeError("denied"))
        with self.assertRaises(RuntimeError):
            observe(lambda:TARGET,approve,lambda:False,collect,Mock(),delay=0)
        collect.assert_not_called()

    def test_changed_window_no_collection(self):
        get=Mock(side_effect=[TARGET,(11,*TARGET[1:])])
        collect=Mock()
        with self.assertRaisesRegex(RuntimeError,"changed"):
            observe(get,Mock(),lambda:False,collect,Mock(),delay=0)
        collect.assert_not_called()

    def test_revoke_after_collection(self):
        revoked=Mock(side_effect=[False,True])
        audit=Mock()
        with self.assertRaisesRegex(RuntimeError,"revoked"):
            observe(lambda:TARGET,Mock(),revoked,
                    lambda target,checkpoint:build_response([row()],20,BOUNDS),audit,delay=0)
        audit.assert_not_called()

if __name__=="__main__":
    print("HS-032 | Semantic desktop awareness",flush=True)
    unittest.main(verbosity=2)
