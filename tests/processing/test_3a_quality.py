"""Dependency-scoped quality for real quad results, independent of process success."""
import sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'src/processing'))
from quality import build_quality

def remesh(passed=True,target=True):
    return {'remesh':{'surface_error':{'passed':passed,'high_to_low':{'p95':.001 if passed else .003},'low_to_high':{'p95':.001}},
        'guidance_checks':{'quad_faces':True,'quad_area':True,'target_faces':target},
        'product_guidance':{'minimum_quad_face_fraction':.95,'minimum_quad_area_fraction':.95,'target_face_relative_tolerance':.10}}}

class QuadQualityTests(unittest.TestCase):
    def test_new_topology_invalidates_old_normal_evidence(self):
        old={'bake':{'normal_validation':{'p95_degrees':.3,'continuous_surface_aliasing':{'p95_degrees':35}}}}
        quality=build_quality('remesh_quad',remesh(),old,'prepared')
        self.assertEqual(quality['normal_fidelity']['status'],'not_evaluated')
        self.assertEqual(quality['geometry']['status'],'passed')
        self.assertEqual(quality['aggregate_status'],'passed')

    def test_face_guidance_is_separate_from_surface_acceptance(self):
        quality=build_quality('remesh_quad',remesh(target=False),{},'prepared')
        self.assertTrue(quality['geometry']['surface_error']['passed'])
        self.assertEqual(quality['aggregate_status'],'quality_limited')
        self.assertIn('QUAD_PRODUCT_GUIDANCE',[reason['code'] for reason in quality['limitations']])

    def test_bake_does_not_erase_quad_geometry_error(self):
        parent=remesh(passed=False);parent['quality']=build_quality('remesh_quad',parent,{},'prepared')
        bake={'bake':{'normal_validation':{'p95_degrees':.3,'continuous_surface_aliasing':{'p95_degrees':4}}}}
        quality=build_quality('bake_textures',bake,parent,'new_uv')
        self.assertEqual(quality['normal_fidelity']['status'],'passed')
        self.assertEqual(quality['geometry']['status'],'quality_limited')
        self.assertIn('QUAD_SURFACE_ERROR',[reason['code'] for reason in quality['limitations']])

if __name__=='__main__':unittest.main()
