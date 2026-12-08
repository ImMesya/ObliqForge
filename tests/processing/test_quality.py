"""Quality inheritance regressions without Blender or source mutation."""
import importlib.util
from pathlib import Path
import unittest

ROOT=Path(__file__).resolve().parents[2]
spec=importlib.util.spec_from_file_location('quality',ROOT/'src/processing/quality.py')
module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)

def baked(value):return {'quality_status':'quality_limited','bake':{'normal_validation':{'p95_degrees':.3,'samples':8192,'continuous_surface_aliasing':{'p95_degrees':value,'samples':8192}}}}

class QualityTests(unittest.TestCase):
    def test_rebake_replaces_normal_limit_without_fake_geometry_defect(self):
        q=module.build_quality('bake_textures',baked(20),baked(33),'old-bake')
        self.assertEqual(q['normal_fidelity']['status'],'passed');self.assertEqual(q['aggregate_status'],'passed')
        self.assertEqual(q['geometry']['status'],'not_evaluated')
        self.assertFalse(any(x['code']=='NORMAL_DETAIL_ALIASING' for x in q['limitations']))
    def test_geometry_limit_survives_uv_and_bake(self):
        source={'optimization':{'quality_status':'quality_limited','surface_error':{'passed':False,'high_to_low':{'p95':.003}}}}
        uv=module.build_quality('unwrap_uv',{'uv':{'status':'passed','raster_overlap_fraction':0,'raster_coverage_fraction':.6}},source,'geometry')
        bake=module.build_quality('bake_textures',baked(20),{'quality':uv},'uv')
        self.assertEqual(bake['geometry']['status'],'quality_limited');self.assertEqual(bake['aggregate_status'],'quality_limited')
        self.assertTrue(any(x['code']=='GEOMETRY_PROCESSING_LIMIT' for x in bake['limitations']))
    def test_new_uv_invalidates_old_normal_evidence(self):
        q=module.build_quality('unwrap_uv',{'uv':{'status':'passed'}},baked(33),'old')
        self.assertEqual(q['normal_fidelity']['status'],'not_evaluated')
        self.assertFalse(any(x['stage']=='normal' for x in q['limitations']))
    def test_export_preserves_normal_reason_and_requires_roundtrip(self):
        q=module.build_quality('export_asset',{},baked(33),'bake')
        self.assertEqual(q['aggregate_status'],'quality_limited');self.assertEqual(q['export_structure']['status'],'pending')
        reason=next(x for x in q['limitations'] if x['code']=='NORMAL_DETAIL_ALIASING')
        self.assertEqual(reason['threshold'],25);self.assertEqual(reason['stage'],'normal');self.assertEqual(reason['source_artifact_id'],'bake')
    def test_efficiency_goal_and_unknown_scale_do_not_become_geometry_gates(self):
        q=module.build_quality('unwrap_uv',{'uv':{'status':'passed','raster_overlap_fraction':0,'raster_coverage_fraction':.49}}, {},'geometry')
        self.assertEqual(q['aggregate_status'],'passed');self.assertEqual(q['uv_efficiency']['engineering_goal'],.5)
        self.assertEqual(q['limitations'][0]['severity'],'information')
    def test_unchanged_threshold_boundary(self):
        self.assertEqual(module.build_quality('bake_textures',baked(25),{},'uv')['normal_fidelity']['status'],'passed')
        self.assertEqual(module.build_quality('bake_textures',baked(25.0001),{},'uv')['normal_fidelity']['status'],'quality_limited')

if __name__=='__main__':unittest.main(verbosity=2)
