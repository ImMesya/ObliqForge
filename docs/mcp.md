# MCP bridge

The bridge forwards MCP calls over stdio to a running ObliqForge worker on the same machine. It uses the official Python SDK. Projects, queues, and processing jobs live in the worker, so they remain available after a client disconnects.

## Set up on Windows

Use Python 3.12 x64. Run the first command from the repository root to download and verify the pinned wheels and create the virtual environment. Run it without `-Download` to prepare from the local wheel cache.

```powershell
pwsh -NoProfile -File scripts/mcp-prepare.ps1 -Download
```

Start the worker using a configured runtime. In your MCP client, set the stdio command to the absolute path of `.local/mcp/venv/Scripts/python.exe`. Pass `-I`, the absolute path of `src/mcp/bridge.py`, `--runtime`, and the absolute path of the worker's runtime directory as separate arguments. For an extracted archive, the bridge script is under `mcp/bridge.py` and still requires a separate Python environment.

## Call the worker

- Start with `get_capabilities` to see available operations and the worker's configuration.
- Use `plan_pipeline`, `reconstruct`, and `job_status` to plan and follow a photo-set reconstruction. Blender processing, photo masks, and LOD generation have their own tools.
- Use `verify_artifact` before reusing an existing result. For FBX, use `list_export_profiles` and `plan_export` to check the source, units, axes, and profile before submitting.
- Reconnect and poll the same `job_id` after a disconnect. If you lost the response to a submission, retry with the same `idempotency_key` and parameters. Use `cancel_job` to stop a job.

`discovery.json` gives the bridge the worker's loopback WebSocket URL and the path to its local token. The bridge reads the token for each request and sends it only to that worker. Use `--allow-previews` only if you want the client to receive images through `get_preview`. The bridge returns bounded metadata by default. Source photos, geometry, textures, and exports remain in the workspace.

To exercise the stdio bridge with the SDK and a synthetic worker, run the protocol checks from the repository root.

```powershell
./.local/mcp/venv/Scripts/python.exe -I tests/mcp_protocol.py
```

See [Worker API](api-v1.md) and the [versioned schema](../api/v1.schema.json) for method contracts.
