param([string]$AvrBin)
$ErrorActionPreference = 'Stop'
$toolchain = 'nightly-2026-06-01'
if (!$AvrBin) {
    $bundled = Join-Path $PSScriptRoot '../../avr/bin'
    $AvrBin = if (Test-Path "$bundled/avr-gcc.exe") { $bundled } else { Split-Path (Get-Command avr-gcc).Source }
}
$AvrBin = (Resolve-Path $AvrBin).Path
$gcc = Join-Path $AvrBin 'avr-gcc.exe'
$rustFlagsBefore = $env:CARGO_ENCODED_RUSTFLAGS
Push-Location $PSScriptRoot
try {
    $build = (New-Item -ItemType Directory -Force target/avr-glue).FullName
    $shim = Join-Path $build 'avr_timing.o'
    & $gcc -mmcu=attiny1616 -DF_CPU=3333333UL -Os -ffunction-sections -c avr_timing.c -o $shim
    if ($LASTEXITCODE) { throw 'AVR timing shim compilation failed.' }
    $env:CARGO_ENCODED_RUSTFLAGS = @('-C','target-cpu=attiny1616','-C',"linker=$gcc",'-C','link-arg=-mmcu=attiny1616','-C',"link-arg=$shim",'-C','link-arg=-Wl,--gc-sections') -join [char]31
    cargo "+$toolchain" build --locked -Z build-std=core --release --target avr-none --features device
    if ($LASTEXITCODE) { throw 'Rust AVR build failed.' }
    $elf = 'target/avr-none/release/tomori-a7.elf'
    New-Item -ItemType Directory -Force dist | Out-Null
    & (Join-Path $AvrBin 'avr-objcopy.exe' | Convert-Path) -O ihex -j .text -j .data $elf dist/tomori-a7-attiny1616.hex
    if ($LASTEXITCODE) { throw 'Intel HEX generation failed.' }
    & (Join-Path $AvrBin 'avr-size.exe' | Convert-Path) $elf
    if ($LASTEXITCODE) { throw 'Size check failed.' }
} finally {
    $env:CARGO_ENCODED_RUSTFLAGS = $rustFlagsBefore
    Pop-Location
}
