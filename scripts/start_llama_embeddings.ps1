<#
.SYNOPSIS
    Starts llama-server.exe on Windows (AMD RX 7800 XT via Vulkan) as an OpenAI-compatible
    embedding server for intfloat/multilingual-e5-large.

.DESCRIPTION
    Run from Windows PowerShell. Uses Vulkan GPU offload on RX 7800 XT (no ROCm SDK needed in WSL2
    and zero WSL2 RAM overhead).

    Prerequisites:
    1. Download latest `llama-*-bin-win-vulkan-x64.zip` from https://github.com/ggml-org/llama.cpp/releases
    2. Download a Q8_0 or F16 GGUF of `intfloat/multilingual-e5-large` (e.g. from Hugging Face:
       `intfloat/multilingual-e5-large` GGUF Q8_0 / F16).
    3. Pass -LlamaServerPath and -ModelPath below (or edit defaults).

    Networking note for WSL2:
    - If WSL2 uses mirrored networking, 127.0.0.1:8088 works directly from WSL2.
    - If WSL2 uses NAT mode (default), bind to 0.0.0.0 (-BindHost "0.0.0.0") and allow port 8088
      from the WSL2 vEthernet interface in Windows Firewall.
#>

param(
    [string]$LlamaServerPath = "D:\AI\llama.cpp\llama-server.exe",
    [string]$ModelPath = "D:\AI\models\multilingual-e5-large-q8_0.gguf",
    [string]$BindHost = "0.0.0.0",
    [int]$Port = 8088,
    [int]$UbatchSize = 4096,
    [int]$BatchSize = 4096
)

if (-not (Test-Path $LlamaServerPath)) {
    Write-Error "llama-server.exe not found at: $LlamaServerPath"
    Write-Host "Download Vulkan Windows release from: https://github.com/ggml-org/llama.cpp/releases"
    exit 1
}

if (-not (Test-Path $ModelPath)) {
    Write-Error "GGUF model not found at: $ModelPath"
    Write-Host "Download Q8_0 or F16 GGUF for intfloat/multilingual-e5-large and pass -ModelPath."
    exit 1
}

Write-Host "Starting llama-server (Vulkan RX 7800 XT) on http://${BindHost}:${Port}/v1/embeddings ..."
& $LlamaServerPath `
    -m $ModelPath `
    --embeddings `
    --pooling mean `
    --host $BindHost `
    --port $Port `
    -ngl 99 `
    -b $BatchSize `
    -ub $UbatchSize `
    --alias "intfloat/multilingual-e5-large"
