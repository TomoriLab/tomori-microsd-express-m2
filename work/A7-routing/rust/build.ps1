param([string]$AvrBin)
$ErrorActionPreference = 'Stop'
$binSuffix = if ($env:OS -eq 'Windows_NT') { '.exe' } else { '' }
$toolchain = 'nightly-2026-06-01'
if (!$AvrBin) {
    $bundled = Join-Path $PSScriptRoot '../../avr/bin'
    $AvrBin = if (Test-Path "$bundled/avr-ld$binSuffix") { $bundled } else { Split-Path (Get-Command avr-ld).Source }
}
$AvrBin = (Resolve-Path $AvrBin).Path
$linker = Join-Path $AvrBin "avr-ld$binSuffix"
$rustFlagsBefore = $env:CARGO_ENCODED_RUSTFLAGS
Push-Location $PSScriptRoot
try {
    $layout = (Resolve-Path attiny1616.ld).Path
    $map = Join-Path $PSScriptRoot 'target/tomori-a7.map'
    $env:CARGO_ENCODED_RUSTFLAGS = @(
        '-Z','unstable-options','-C','target-cpu=attiny1616','-C',"linker=$linker",'-C','linker-flavor=gnu',
        '-C','link-arg=-mavrxmega3','-C',"link-arg=-T$layout",'-C',"link-arg=-Map=$map",
        '-C','link-arg=--gc-sections'
    ) -join [char]31
    cargo "+$toolchain" build --locked -Z build-std=core --target-dir target --release --target avr-none --features device
    if ($LASTEXITCODE) { throw 'Rust AVR build failed.' }
    $elf = 'target/avr-none/release/tomori-a7.elf'
    $inputs = @(Select-String -LiteralPath $map -Pattern '^LOAD ' | ForEach-Object { $_.Line.Substring(5) })
    if (!$inputs -or ($inputs | Where-Object {
        $_ -ne 'linker stubs' -and
        (Split-Path -Leaf $_) -notmatch '^(tomori_a7-.*\.rcgu\.o|lib(core|compiler_builtins)-[0-9a-f]+\.rlib)$'
    })) { throw 'Unexpected input in the AVR linker map.' }
    $undefined = & (Join-Path $AvrBin "avr-nm$binSuffix") -u $elf
    if ($LASTEXITCODE -or $undefined) { throw 'The firmware has unresolved symbols.' }
    $objcopy = Join-Path $AvrBin "avr-objcopy$binSuffix"
    # Some Linux AVR binutils reject an architecture-free IHEX-to-binary copy.
    $decoder = if ($IsLinux) { (Get-Command objcopy).Source } else { $objcopy }
    $scratch = New-Item -ItemType Directory -Force "target/check-$([guid]::NewGuid().ToString('N'))"
    $hex = Join-Path $scratch 'firmware.hex'
    $flash = Join-Path $scratch 'from-elf.bin'
    $decoded = Join-Path $scratch 'from-hex.bin'
    & $objcopy -O ihex -j .text -j .rodata -j .data $elf $hex
    if ($LASTEXITCODE) { throw 'Intel HEX generation failed.' }
    & $objcopy -O binary -j .text -j .rodata -j .data $elf $flash
    if ($LASTEXITCODE) { throw 'ELF flash extraction failed.' }
    & $decoder -I ihex -O binary $hex $decoded
    if ($LASTEXITCODE -or (Get-FileHash $flash).Hash -ne (Get-FileHash $decoded).Hash) {
        throw 'Intel HEX and the ELF flash image disagree.'
    }
    if ((Get-Item $flash).Length -gt 16384) { throw 'Image exceeds ATtiny1616 flash.' }
    & (Join-Path $AvrBin "avr-size$binSuffix" | Convert-Path) $elf
    if ($LASTEXITCODE) { throw 'Size check failed.' }
    New-Item -ItemType Directory -Force dist | Out-Null
    Copy-Item -LiteralPath $hex -Destination dist/tomori-a7-attiny1616.hex
} finally {
    if ($scratch) {
        foreach ($file in @($hex, $flash, $decoded)) {
            if ($file -and (Test-Path -LiteralPath $file)) { Remove-Item -LiteralPath $file }
        }
        Remove-Item -LiteralPath $scratch.FullName
    }
    $env:CARGO_ENCODED_RUSTFLAGS = $rustFlagsBefore
    Pop-Location
}
