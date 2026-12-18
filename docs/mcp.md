# MCP bridge

Optimize static FBX or GLB assets through the same local worker as Studio. The MCP bridge forwards calls over stdio to the running worker on the same machine. It uses the official Python SDK. Projects, queues, and processing jobs live in the worker, so they remain available after a client disconnects.

## Set up on Windows

Use Python 3.12 x64. Run the first command from the repository root to download and verify the pinned wheels and create the virtual environment. Run it without `-Download` to prepare from the local wheel cache.

```powershell
pwsh -NoProfile -File scripts/mcp-prepare.ps1 -Download
```

Start the worker using a configured runtime. In your MCP client, set the stdio command to the absolute path of `.local/mcp/venv/Scripts/python.exe`. Pass `-I`, the absolute path of `src/mcp/bridge.py`, `--runtime`, and the absolute path of the worker's runtime directory as separate arguments. For an extracted archive, the bridge script is under `mcp/bridge.py` and still requires a separate Python environment.

## Optimize a model

- Start with `get_capabilities` to see available operations and the worker's configuration.
- Call `import_mesh` with a local static FBX or GLB, then use the completed `artifact_id` as `source_artifact_id` in `optimize_game_asset`. Use `job_status` to find the independently checked GLB/OBJ and its quality results.
- To find an older imported model, check `get_capabilities.optimizer_history`, then request `list_artifacts` with `include_imports: true`. Look in both `artifacts` and `older_imports`. Skip entries with `effective_usability: false`.
- Use `verify_artifact` before reusing an existing result. For FBX, use `list_export_profiles` and `plan_export` to check the source, units, axes, and profile before submitting.
- Reconnect and poll the same `job_id` after a disconnect. If you lost the response to a submission, retry with the same `idempotency_key` and parameters. Use `cancel_job` to stop a job.

For the same workflow from PowerShell, see [CLI examples](api-v1.md#optimize-a-model). The optional [Photos workspace](photo-reconstruction.md) uses separate reconstruction and mask calls.

## Connection and data

`discovery.json` gives the bridge the worker's loopback WebSocket URL and the path to its local token. The bridge reads the token for each request and sends it only to that worker. Use `--allow-previews` only if you want the client to receive images through `get_preview`. The bridge returns bounded metadata by default. Source photos, geometry, textures, and exports remain in the workspace.

To exercise the stdio bridge with the SDK and a synthetic worker, run the protocol checks from the repository root.

```powershell
./.local/mcp/venv/Scripts/python.exe -I tests/mcp_protocol.py
```

See [Worker API](api-v1.md) and the [versioned schema](../api/v1.schema.json) for method contracts.
