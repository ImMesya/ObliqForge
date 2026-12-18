"""Selection and API contract only. No Blender installation or GPU required."""
import ast
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src/processing"))
from cycles_devices import POLICIES, select_device


def device(backend, index=0):
    return SimpleNamespace(name=backend, type=backend, id=f"{backend}_{index}", use=True)


class Devices:
    def __init__(self, *backends):
        self.devices = [device("CPU"), *(device(name) for name in backends)]
        self.calls = []

    def get_devices_for_type(self, backend):
        self.calls.append(backend)
        return [d for d in self.devices if d.type in (backend, "CPU") and d.id.endswith("_0")]


class Selection(unittest.TestCase):
    def select(self, prefs, policy, effective, fallback=False):
        cycles = SimpleNamespace()
        report = select_device(prefs, cycles, policy, fallback)
        self.assertEqual(report["effective"], effective)
        self.assertEqual(report["requested"], policy)
        self.assertEqual(cycles.device, "CPU" if effective == "CPU" else "GPU")
        self.assertEqual(report["fallback"], effective == "CPU" and policy != "cpu_only")
        self.assertEqual([d.id for d in prefs.devices if d.use], [effective+"_0"])
        self.assertEqual([d["type"] for d in report["devices"]], [effective])
        return report

    def test_automatic_order(self):
        for policy in ("gpu_preferred", "gpu_required"):
            prefs = Devices("CUDA", "HIP")
            self.select(prefs, policy, "CUDA")
            self.assertEqual(prefs.calls, ["CUDA"])
            prefs = Devices("HIP")
            prefs.devices.extend([device("CUDA", 1), device("HIP", 1)])
            self.select(prefs, policy, "HIP")
            self.assertEqual(prefs.calls, ["CUDA", "HIP"])

    def test_unsupported_cuda_build(self):
        class HipOnly(Devices):
            def __setattr__(self, name, value):
                if name == "compute_device_type" and value == "CUDA":
                    raise TypeError("unavailable in this build")
                super().__setattr__(name, value)

        result = self.select(HipOnly("HIP"), "gpu_preferred", "HIP", True)
        self.assertIn("CUDA", result["unavailable_backends"][0])

    def test_explicit_policy(self):
        for policy, wanted, other in (("hip_required", "HIP", "CUDA"), ("cuda_required", "CUDA", "HIP")):
            prefs = Devices(wanted, other)
            self.select(prefs, policy, wanted)
            self.assertEqual(prefs.calls, [wanted])
            with self.assertRaisesRegex(ValueError, "GPU_UNAVAILABLE: " + wanted):
                select_device(Devices(other), SimpleNamespace(), policy, True)

    def test_cpu_policy_and_opt_in_fallback(self):
        prefs = Devices("CUDA", "HIP")
        self.select(prefs, "cpu_only", "CPU")
        self.assertFalse(prefs.calls)
        result = self.select(Devices(), "gpu_preferred", "CPU", True)
        self.assertIn("HIP", result["fallback_reason"])
        self.assertIn("CUDA", result["fallback_reason"])
        for policy, fallback in (("gpu_preferred", False), ("gpu_required", True), ("gpu_required", False)):
            with self.assertRaisesRegex(ValueError, "GPU_UNAVAILABLE"):
                select_device(Devices(), SimpleNamespace(), policy, fallback)
        with self.assertRaisesRegex(ValueError, "INVALID_DEVICE_POLICY"):
            select_device(Devices(), SimpleNamespace(), "fake", True)

    def test_published_policies(self):
        schema = json.loads((ROOT/"api/v1.schema.json").read_text(encoding="utf-8"))
        fields = []

        def visit(item):
            if isinstance(item, dict):
                for key, field in item.items():
                    if key in ("device_policy", "bake_device"):
                        self.assertEqual(set(field["enum"]), set(POLICIES))
                        fields.append(key)
                    visit(field)
            elif isinstance(item, list):
                for sub in item:
                    visit(sub)

        visit(schema)
        self.assertEqual(fields.count("device_policy"), 4)
        self.assertEqual(fields.count("bake_device"), 2)
        bridge = ast.parse((ROOT/"src/mcp/bridge.py").read_text(encoding="utf-8"))
        policies = next(stmt.value for stmt in bridge.body if isinstance(stmt, ast.Assign)
                        and getattr(stmt.targets[0], "id", None) == "BAKE_DEVICE_POLICIES")
        self.assertEqual(set(ast.literal_eval(policies)), set(POLICIES))


if __name__ == "__main__":
    unittest.main()
