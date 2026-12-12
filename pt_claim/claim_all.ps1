param(
    [int]$MaxPerSite = 30,
    [int]$Workers = 2,
    [switch]$DryRun,
    [switch]$SkipExport,
    [switch]$SkipViewclaims
)

$ErrorActionPreference = "Stop"
$pkg = $PSScriptRoot
$repo = Split-Path -Parent $pkg
Set-Location $repo

# 1) 从 MoviePilot 数据库导出最新站点和 Cookie
if (-not $SkipExport) {
    & "C:\CommonTools\MoviePilot-v3\runtime\venv\Scripts\python.exe" `
        "pt_claim\tools\mp_sites_export.py" --out "pt_claim\sites_mp.yaml"
}

# 2) 巡检 + 认领 NexusPHP / 认领池
$claimArgs = @(
    "pt_claim\pt_claim.py", "claim",
    "--sites", "pt_claim\sites_mp.yaml",
    "--config", "pt_claim\config.yaml",
    "--max-claims-per-site", $MaxPerSite,
    "--max-candidates", 900,
    "--workers", $Workers
)
if ($DryRun) {
    $claimArgs += "--dry-run"
} else {
    $claimArgs += "--apply"
}
python @claimArgs

# 3) viewclaims.php 型（学校/猫站）。猫站做种列表会被 403，需要先导出 tid 文件。
if (-not $SkipViewclaims) {
    $viewArgs = @(
        "pt_claim\claim_viewclaims.py", "--site", "学校",
        "--sites", "pt_claim\sites_mp.yaml",
        "--max-claims", $MaxPerSite
    )
    if ($DryRun) { $viewArgs += "--dry-run" }
    python @viewArgs

    $catTids = "pt_claim\data\pterclub_tids_page0.json"
    if (Test-Path $catTids) {
        $catArgs = @(
            "pt_claim\claim_viewclaims.py", "--site", "猫站",
            "--sites", "pt_claim\sites_mp.yaml",
            "--tids-file", $catTids,
            "--max-claims", $MaxPerSite
        )
        if ($DryRun) { $catArgs += "--dry-run" }
        python @catArgs
    } else {
        Write-Output "跳过猫站：没有 $catTids，先用 wb_audit.py 或浏览器导出做种 tid"
    }
}
