# Gemini Workspace server

The Windows and Android clients connect to this shared server. Users create their own accounts. The server owner supplies the Gemini API key.

## Hosting

Deploy this folder as a Docker service on a host that provides an HTTPS address. Mount a persistent volume at /data. Configure these environment variables in the hosting dashboard.

- GEMINI_API_KEY: your Gemini API key
- WORKSPACE_SECRET: a long random value generated for this deployment; keep it stable
- PUBLIC_ORIGIN: the exact public HTTPS origin, for example https://workspace.example.com

After deployment, enter the HTTPS origin in the Windows setup or Android server settings. Use the same address on both devices.

## Local server preview with Docker

The following commands build and run the server on your computer. Set the variables in your own environment first.

    docker build -t gemini-workspace .
    docker run --rm -p 8080:8080 -v workspace-data:/data -e GEMINI_API_KEY -e WORKSPACE_SECRET -e PUBLIC_ORIGIN=http://127.0.0.1:8080 -e LOCAL_HTTP=1 gemini-workspace

Open http://127.0.0.1:8080 on the computer. The packaged clients require HTTPS and are intended for a hosted address.

## Notes

The database is separate from the earlier local app's chat.db or workspace.db. The volume must persist across deployments. Gemini API usage is billed to the server owner's project where applicable. Add account and usage limits before opening registration to the general public. Uploaded files and prompts are sent to Gemini. Voice features depend on browser or WebView support.
