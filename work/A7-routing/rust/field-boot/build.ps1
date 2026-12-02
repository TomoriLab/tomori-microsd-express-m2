param([string]$AvrBin, [switch]$ValidationBaseline)
$ErrorActionPreference = "Stop"
$previousFlags = $env:CARGO_ENCODED_RUSTFLAGS
$root = $PSScriptRoot
$layout = Join-Path $root "region.ld"
if (!$AvrBin) { $AvrBin = Join-Path $root "../../../avr/bin" }
$AvrBin = (Resolve-Path $AvrBin).Path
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
            "-C","linker=$AvrBin/avr-ld.exe","-C","linker-flavor=gnu","-C","link-arg=-mavrxmega3",
            "-C","link-arg=--defsym=__region_start=$base","-C","link-arg=--defsym=__region_length=$size",
            "-C","link-arg=-T$layout","-C","link-arg=-Map=$build/$part.map","-C","link-arg=--gc-sections")
        $destination = $out
        if (!$isApp) { $flags += @("-C","link-arg=--relax") }
        if ($part -eq "baseline-app") {
            $flags += @("-C","link-arg=--relax")
            $destination = New-Item -ItemType Directory -Force (Join-Path $target "validation")
        }
        $env:CARGO_ENCODED_RUSTFLAGS = $flags -join [char]31
        $extra = if ($isApp) { @("--features","device") } else { @() }
        cargo +nightly-2026-06-01 build --locked -Z build-std=core --target-dir $build --manifest-path $manifest --release --target avr-none @extra
        if ($LASTEXITCODE) { throw "$part Rust AVR build failed" }
        $elf = Join-Path $build "avr-none/release/$name.elf"
        $undefined = & "$AvrBin/avr-nm.exe" -u $elf
        if ($LASTEXITCODE -or $undefined) { throw "Unresolved symbols in $part" }
        $vector = & "$AvrBin/avr-nm.exe" -n $elf | Select-String '^(\w+) \w __vectors$'
        if (!$vector -or [Convert]::ToInt32($vector.Matches[0].Groups[1].Value,16) -ne [Convert]::ToInt32($base,16)) {
            throw "$part vectors are not at the assigned flash base"
        }
        & "$AvrBin/avr-size.exe" $elf
        foreach ($format in @("ihex","binary")) {
            $ext = if ($format -eq "ihex") { "hex" } else { "bin" }
            & "$AvrBin/avr-objcopy.exe" -O $format -j .text -j .rodata -j .data $elf "$destination/$part.$ext"
            if ($LASTEXITCODE) { throw "Cannot extract $part $format" }
        }
        & "$AvrBin/avr-objcopy.exe" -I ihex -O binary "$destination/$part.hex" "$build/hex.bin"
        if ($LASTEXITCODE -or (Get-FileHash "$build/hex.bin").Hash -ne (Get-FileHash "$destination/$part.bin").Hash) {
            throw "ELF and emitted $part HEX bytes disagree"
        }
    }
} finally {
    $env:CARGO_ENCODED_RUSTFLAGS = $previousFlags
}
