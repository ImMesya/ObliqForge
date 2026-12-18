from pathlib import Path
import sys, json, hashlib, tempfile, unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/"scripts"))
from unreal_game_asset import bundle_info,import_game_asset

class TestBundle(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / 'textures').mkdir()
        (self.root / 'asset.fbx').write_bytes(b"sample")
        self.save('export.json',dict(profile=dict(id='fbx-unreal-static-v1'),statistics=dict(triangles=24)))
        self.save('validation.json',dict(status='passed'))
        self.maps = {}
        for kind in ('color','normal','orm'):
            name = f'textures/material_000_{kind}.png'
            path = self.root / name
            path.write_bytes(kind.encode())
            self.maps[kind] = dict(path=name,sha256=self.sha(path))
        self.maps['orm'].update(srgb=False,channels=dict(r='occlusion',g='roughness',b='metallic'))
        self.seal()

    def save(self, name, data):
        (self.root / name).write_text(json.dumps(data),encoding='utf8')

    @staticmethod
    def sha(path):
        return hashlib.sha256(path.read_bytes()).hexdigest()

    def seal(self):
        self.save('materials.json',dict(materials=[dict(maps=self.maps,normal_convention='DirectX')]))
        self.save('SHA256SUMS.json',dict(files={p.relative_to(self.root).as_posix():self.sha(p)
            for p in self.root.rglob('*') if p.is_file() and p.name != 'SHA256SUMS.json'}))

    def test_single_slot(self):
        self.assertEqual(bundle_info(self.root)[1],24)

    def test_invalid_destination_before_editor_call(self):
        for path in ('/Game','/Game/../Engine','/Game/Work//Old','/Other/Work'):
            with self.assertRaises(ValueError):
                import_game_asset(self.root,path)

    def test_changed_map(self):
        (self.root / self.maps['orm']['path']).write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError,'Hash mismatch'):
            bundle_info(self.root)

    def test_swapped_maps_even_with_fresh_receipt(self):
        self.maps['color'],self.maps['normal'] = self.maps['normal'],self.maps['color']
        self.seal()
        with self.assertRaisesRegex(ValueError,'Unexpected map binding'):
            bundle_info(self.root)

    def test_orm_is_linear(self):
        self.maps['orm']['srgb'] = True
        self.seal()
        with self.assertRaisesRegex(ValueError,'linear ORM'):
            bundle_info(self.root)


if __name__ == '__main__':
    unittest.main()
