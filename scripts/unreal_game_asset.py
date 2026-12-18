"""Import one trusted, extracted ObliqForge game FBX bundle in Unreal Editor.

The caller supplies an unused /Game/... folder. No existing mesh or material
    is selected or overwritten. Keep the export's baked shading basis and LOD 0.
"""
import hashlib
import json
from pathlib import Path
import re


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(path):
    with path.open("rb") as file:
        value = hashlib.sha256()
        for block in iter(lambda: file.read(1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()


def bundle_info(directory):
    """Check receipts and the single-material export contract before any import."""
    root = Path(directory).resolve(strict=True)
    hashes = json.loads((root / "SHA256SUMS.json").read_bytes())["files"]

    def checked(name):
        file = (root / name).resolve(strict=True)
        require(file.is_relative_to(root) and file.is_file(), f"Outside bundle: {name}")
        require(digest(file) == hashes.get(name), f"Hash mismatch: {name}")
        return file

    export = json.loads(checked("export.json").read_bytes())
    require(export["profile"]["id"] == "fbx-unreal-static-v1", "Use the Unreal static FBX profile")
    require(json.loads(checked("validation.json").read_bytes())["status"] == "passed", "Invalid FBX")
    slots = json.loads(checked("materials.json").read_bytes())["materials"]
    require(len(slots) == 1 and slots[0]["normal_convention"] == "DirectX", "Expected one DirectX material")
    maps = slots[0]["maps"]
    orm = maps.get("orm", {})
    require(orm.get("channels") == {"r": "occlusion", "g": "roughness", "b": "metallic"}
            and orm.get("srgb") is False, "Expected a packed linear ORM map")
    paths = {"fbx": checked("asset.fbx")}
    for kind in ("color", "normal", "orm"):
        name = f"textures/material_000_{kind}.png"
        require(maps[kind]["path"] == name and maps[kind]["sha256"] == hashes.get(name),
                f"Unexpected map binding: {kind}")
        paths[kind] = checked(name)
    return paths, export["statistics"]["triangles"]


def import_game_asset(directory, destination):
    """Return the imported mesh and a receipt for the material and its inputs."""
    require(re.fullmatch(r"/Game(?:/[A-Za-z0-9_]+)+", destination), "Use /Game/Folder/ModelName")
    paths, expected = bundle_info(directory)
    import unreal as ue

    assets = ue.EditorAssetLibrary
    require(not assets.does_directory_exist(destination) and not assets.does_asset_exist(destination),
            f"Choose a new destination: {destination}")
    tools = ue.AssetToolsHelpers.get_asset_tools()
    editor = ue.MaterialEditingLibrary
    world = ue.get_editor_subsystem(ue.UnrealEditorSubsystem).get_editor_world()

    def finish():
        ue.SystemLibrary.execute_console_command(world, "Editor.AsyncAssetCompilationFinishAll")

    def add(path, folder):
        task = ue.AssetImportTask()
        task.filename = str(path)
        task.destination_path = folder
        task.automated = True
        task.replace_existing = False
        task.save = True
        if path == paths["fbx"]:
            # The normal map is expressed in this exact mesh's corner frames.
            # An automatic recompute can turn smooth reflections into facets.
            options = ue.FbxImportUI()
            options.set_editor_property("automated_import_should_detect_type", False)
            options.set_editor_property("mesh_type_to_import", ue.FBXImportType.FBXIT_STATIC_MESH)
            options.set_editor_property("import_mesh", True)
            options.set_editor_property("import_textures", False)
            options.set_editor_property("import_materials", False)
            data = options.get_editor_property("static_mesh_import_data")
            data.set_editor_property("normal_import_method", ue.FBXNormalImportMethod.FBXNIM_IMPORT_NORMALS_AND_TANGENTS)
            data.set_editor_property("build_nanite", False)
            data.set_editor_property("remove_degenerates", False)
            task.options = options
        tools.import_asset_tasks([task])
        finish()

    def save(obj):
        require(assets.save_loaded_asset(obj, only_if_is_dirty=False), f"Unable to save {obj.get_path_name()}")

    add(paths["fbx"], destination)
    inventory = assets.list_assets(destination, recursive=True, include_folder=False)
    meshes = [obj for obj in map(ue.load_asset, inventory) if isinstance(obj, ue.StaticMesh)]
    require(len(meshes) == 1, "Expected one static mesh")
    mesh = meshes[0]
    require(mesh.get_static_mesh_description(0).get_triangle_count() == expected, "LOD 0 triangle count changed")
    require(mesh.get_num_triangles(0) == expected and not mesh.has_valid_nanite_data(),
            "Unreal changed the fixed runtime mesh")
    slots = mesh.get_editor_property("static_materials")
    require(len(slots) == 1, "Expected one material slot")
    bindings = {}
    if isinstance(slots[0].material_interface, ue.MaterialInstanceConstant):
        for parameter in slots[0].material_interface.get_editor_property("texture_parameter_values"):
            texture = parameter.get_editor_property("parameter_value")
            if texture:
                key = parameter.get_editor_property("parameter_info").get_editor_property("name")
                bindings[str(key)] = texture.get_path_name()
    material = tools.create_asset("M_ObliqForge", destination, ue.Material, ue.MaterialFactoryNew())
    require(material, "Could not create the game material")
    channels = {}

    def sample(kind, sampler, compression, outputs, y):
        path = paths[kind]
        name = destination + "/" + path.stem
        if not assets.does_asset_exist(name):
            folder = destination + "/Channels"
            add(path, folder)
            name = folder + "/" + path.stem
        texture = ue.load_asset(name)
        require(isinstance(texture, ue.Texture2D), f"Missing texture {name}")
        texture.set_editor_property("compression_settings", compression)
        texture.set_editor_property("srgb", kind == "color")
        texture.set_editor_property("flip_green_channel", False)
        save(texture)
        node = editor.create_material_expression(material, ue.MaterialExpressionTextureSample, -500, y)
        node.set_editor_property("texture", texture)
        node.set_editor_property("sampler_type", sampler)
        for output, prop in outputs:
            target = getattr(ue.MaterialProperty, "MP_" + prop)
            require(editor.connect_material_property(node, output, target), f"Could not connect {prop}")
            channels[prop] = dict(path=texture.get_path_name(), output=output, srgb=kind == "color",
                                  green_flip=False, compression=str(compression))

    samplers = ue.MaterialSamplerType
    formats = ue.TextureCompressionSettings
    sample("color", samplers.SAMPLERTYPE_COLOR, formats.TC_DEFAULT, [("RGB", "BASE_COLOR")], -400)
    sample("normal", samplers.SAMPLERTYPE_NORMAL, formats.TC_NORMALMAP, [("RGB", "NORMAL")], -50)
    sample("orm", samplers.SAMPLERTYPE_MASKS, formats.TC_MASKS,
           [("R", "AMBIENT_OCCLUSION"), ("G", "ROUGHNESS"), ("B", "METALLIC")], 300)
    editor.recompile_material(material)
    finish()
    mesh.set_material(0, material)
    save(material)
    save(mesh)
    return mesh, dict(default_bindings=bindings, channels=channels, inventory=list(inventory),
                      normal_policy="import_normals_and_tangents", nanite=False,
                      material=material.get_path_name(), fbx_sha256=digest(paths["fbx"]))
