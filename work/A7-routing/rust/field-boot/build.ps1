param([string]$AvrBin, [switch]$ValidationBaseline)
$ErrorActionPreference = "Stop"
$binSuffix = if ($env:OS -eq "Windows_NT") { ".exe" } else { "" }
$previousFlags = $env:CARGO_ENCODED_RUSTFLAGS
$root = $PSScriptRoot
$layout = Join-Path $root "region.ld"
if (!$AvrBin) {
    $bundled = Join-Path $root "../../../avr/bin"
    $AvrBin = if (Test-Path "$bundled/avr-ld$binSuffix") { $bundled } else { Split-Path (Get-Command avr-ld).Source }
}
$AvrBin = (Resolve-Path $AvrBin).Path
$decoder = if ($IsLinux) { (Get-Command objcopy).Source } else { Join-Path $AvrBin "avr-objcopy$binSuffix" }
$out = New-Item -ItemType Directory -Force (Join-Path $root "dist")
$target = New-Item -ItemType Directory -Force (Join-Path $root "target")
try {
    $parts = @("app","boot")
    if ($ValidationBaseline) { $parts += "baseline-app" }
    foreach ($part in $parts) {
        $isApp = $part -ne "boot"
        $base = if ($isApp) { "0x1e00" } else { "0" }
        $size = if ($isApp) { "0x2200" } else { "0x1e00" }
        $manifest = if ($isApp) { Join-Path $root "../Cargo.toml" } else { Join-Path $root "Cargo.toml" }
        $name = if ($isApp) { "tomori-a7" } else { "tomori-field-boot" }
        $build = New-Item -ItemType Directory -Force (Join-Path $target $part)
        $flags = @("-Z","unstable-options","-C","target-cpu=attiny1616",
            "-C","linker=$AvrBin/avr-ld$binSuffix","-C","linker-flavor=gnu","-C","link-arg=-mavrxmega3",
            "-C","link-arg=--defsym=__region_start=$base","-C","link-arg=--defsym=__region_length=$size",
            "-C","link-arg=-T$layout","-C","link-arg=-Map=$build/$part.map","-C","link-arg=--gc-sections")
        $destination = $out
        if (!$isApp) { $flags += @("-C","link-arg=--relax") }
        if ($part -eq "baseline-app") {
            $flags += @("-C","link-arg=--relax")
            $destination = New-Item -ItemType Directory -Force (Join-Path $target "validation")
        }
        $env:CARGO_ENCODED_RUSTFLAGS = $flags -join [char]31
        cargo +nightly-2026-06-01 build --locked -Z build-std=core --target-dir $build --manifest-path $manifest --release --target avr-none --features device
        if ($LASTEXITCODE) { throw "$part Rust AVR build failed" }
        $elf = Join-Path $build "avr-none/release/$name.elf"
        $undefined = & "$AvrBin/avr-nm$binSuffix" -u $elf
        if ($LASTEXITCODE -or $undefined) { throw "Unresolved symbols in $part" }
        $vector = & "$AvrBin/avr-nm$binSuffix" -n $elf | Select-String '^(\w+) \w __vectors$'
        if (!$vector -or [Convert]::ToInt32($vector.Matches[0].Groups[1].Value,16) -ne [Convert]::ToInt32($base,16)) {
            throw "$part vectors are not at the assigned flash base"
        }
        & "$AvrBin/avr-size$binSuffix" $elf
        foreach ($format in @("ihex","binary")) {
            $ext = if ($format -eq "ihex") { "hex" } else { "bin" }
            & "$AvrBin/avr-objcopy$binSuffix" -O $format -j .text -j .rodata -j .data $elf "$destination/$part.$ext"
            if ($LASTEXITCODE) { throw "Cannot extract $part $format" }
        }
        & $decoder -I ihex -O binary "$destination/$part.hex" "$build/hex.bin"
        if ($LASTEXITCODE -or (Get-FileHash "$build/hex.bin").Hash -ne (Get-FileHash "$destination/$part.bin").Hash) {
            throw "ELF and emitted $part HEX bytes disagree"
        }
    }
} finally {
    $env:CARGO_ENCODED_RUSTFLAGS = $previousFlags
}
