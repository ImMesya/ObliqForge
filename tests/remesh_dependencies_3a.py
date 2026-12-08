"""Verify downstream-only changes on an existing real quad route."""
import argparse, time
from pathlib import Path
from processing_runtime import Run, hashes


def main(args):
    run = Run(args)
    run.report['scope'] = 'Real Buddha native worker: UV resolution and container dependency boundaries; exact remesh cache has a separate receipt'
    quad = run.source(args.quad_artifact_id)
    baked = run.source(args.baked_artifact_id)
    before = {x['artifact_id']: hashes(x) for x in (quad, baked)}
    try:
        assert quad['kind'] == 'quad_mesh' and baked['kind'] == 'baked_mesh'
        uv = run.job('same-quad-new-2048-uv', 'unwrap_uv', args.quad_artifact_id,
                     dict(resolution=2048, padding_px=16, uv_profile='smart66-concave-v2', shading_policy='preserve'))
        m = uv['artifact']['manifest']
        assert m['lineage']['quad_artifact_id'] == args.quad_artifact_id
        old = quad['manifest']['processing']['native_topology']['signature']
        new = m['processing']['native_topology']['signature']
        for key in ['positions', 'face_sizes', 'face_indices', 'corner_normals', 'smooth_faces']:
            assert old[key] == new[key], key
        assert 'bake' not in m['processing']
        run.passed('resolution-change-preserves-quad-without-remesh-or-stale-maps', artifact_id=m['artifact_id'])
        exported = run.job('same-bake-blend-container', 'export_asset', args.baked_artifact_id,
                           dict(format='blend', allow_unknown_scale=True, scale=1, roughness=.8, metallic=0))
        m = exported['artifact']['manifest']
        assert m['processing']['roundtrip_validation']['validation']['blend']['status'] == 'passed'
        assert m['processing']['bake']['quad_binding'] == baked['manifest']['processing']['bake']['quad_binding']
        for name in ['color.png', 'normal.png', 'ao.png']:
            assert m['files'][name] == baked['manifest']['files'][name]
        run.passed('container-change-without-remesh-uv-or-bake', artifact_id=m['artifact_id'], unchanged_maps=True)
        run.report['state'] = 'passed'
    except Exception as error:
        run.report.update(state='failed', error=repr(error))
        raise
    finally:
        run.report['inputs_unchanged'] = all(hashes(x) == before[x['artifact_id']] for x in (quad, baked))
        run.report['finished_unix'] = time.time(); run.save(); print(args.output / 'report.json')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    for name in ['runtime', 'cli', 'output']:
        parser.add_argument('--' + name, type=Path, required=True)
    for name in ['project-id', 'source-artifact-id', 'quad-artifact-id', 'baked-artifact-id']:
        parser.add_argument('--' + name, required=True)
    parser.add_argument('--timeout', type=int, default=600)
    main(parser.parse_args())
