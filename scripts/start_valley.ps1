<#
.SYNOPSIS
Runs the local dashboard-controlled L_AeroValley world on Windows.
.DESCRIPTION
Start the API and dashboard as described in docs/experiments.md. Balanced keeps
the project materials and camera resolution, and reduces the cost of shadows,
reflections and indirect lighting for integrated GPUs. Project uses your
existing Unreal rendering settings. Offscreen still renders camera frames.
#>
[CmdletBinding()]
param(
    [string]$Engine = "$env:ProgramFiles\Epic Games\UE_5.8",
    [ValidateSet('Balanced','Project')][string]$Profile = 'Balanced',
    [switch]$Offscreen,
    [ValidateRange(0, 10000)][int]$ProfileFrames = 0
)
$ErrorActionPreference = 'Stop'
$project = (Resolve-Path (Join-Path $PSScriptRoot '../unreal/AeroSentineal/AeroSentineal.uproject')).Path
$editor = Join-Path $Engine 'Engine/Binaries/Win64/UnrealEditor-Cmd.exe'
if (!(Test-Path -LiteralPath $editor)) { throw "Could not find $editor. Supply -Engine with your UE 5.8 installation." }
$options = @($project, '/Game/AeroSentinel/World/Levels/L_AeroValley', '-game', '-windowed', '-ResX=1280', '-ResY=720', '-NoLiveCoding')
$commands = @()
if ($Profile -eq 'Balanced') {
    $commands += 'sg.GlobalIlluminationQuality 1','sg.ReflectionQuality 1','sg.ShadowQuality 1','r.ScreenPercentage 75'
}
if ($ProfileFrames) {
    # Hold the dock view and weather while comparing profiles on the same GPU.
    $commands += 'aero.Weather clear','slomo 0.001','t.MaxFPS 0'
    $options += "-csvCaptureFrames=$ProfileFrames",'-csvGpuStats','-NoVSync','-ExitAfterCsvProfiling'
    $options += "-AeroBridgeDir=$(Join-Path (Split-Path $project) 'Saved/GraphicsProfile/Bridge')"
    $options += '-ini:Game:[/Script/AeroSentineal.AeroSimSettings]:DatasetRootDirectory=Saved/GraphicsProfile/Captures'
} else {
    $options += '-ini:Game:[/Script/AeroSentineal.AeroSimSettings]:DatasetRootDirectory=Saved/ValleyManaged'
}
if ($commands) { $options += "-ExecCmds=$($commands -join ',')" }
if (!$ProfileFrames -and $env:AEROSENTINEL_UNREAL_BRIDGE_DIR) {
    $options += "-AeroBridgeDir=$env:AEROSENTINEL_UNREAL_BRIDGE_DIR"
}
if ($Offscreen) { $options += @('-RenderOffscreen', '-nosound', '-unattended') }
& $editor @options
exit $LASTEXITCODE
