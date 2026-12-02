mod firmware;
#[cfg(target_os = "linux")]
mod linux;
#[cfg(target_os = "linux")]
mod live;
#[cfg(any(target_os = "macos", test))]
mod macos;
mod output;
#[cfg(any(target_os = "linux", target_os = "macos", test))]
mod pci_layout;
#[cfg(all(target_os = "linux", tomori_qemu_fixture))]
#[path = "../../../simulation/qemu/fixture-linux.rs"]
mod qemu_listing;
#[cfg(target_os = "linux")]
mod qualification;
#[cfg(target_os = "windows")]
mod windows;

#[derive(Debug, PartialEq, Eq)]
pub(crate) struct Adapter {
    pub location: String,
    pub models: Vec<Option<String>>,
}

const HELP: &str = "tomorisdctl [list] [--json]
tomorisdctl firmware inspect PACKAGE
tomorisdctl firmware simulate PACKAGE --eeprom FACTORY_IMAGE --out NEW_IMAGE
tomorisdctl firmware update PACKAGE [--device BDF]

Update stages a per-unit package on a qualified, empty, powered-off Linux slot.
The bootloader authenticates and installs it on cold start with the slot empty and eject button held.";

fn adapters() -> Result<Vec<Adapter>, String> {
    #[cfg(target_os = "linux")]
    return linux::scan();
    #[cfg(target_os = "macos")]
    return macos::scan();
    #[cfg(target_os = "windows")]
    return windows::scan();
    #[allow(unreachable_code)]
    Err("unsupported host platform".into())
}

#[cfg(target_os = "linux")]
fn update(package: &firmware::Package, location: Option<&str>) -> Result<String, String> {
    let devices = adapters()?;
    let mut matches = devices
        .iter()
        .filter_map(|device| device.location.rsplit('/').next())
        .filter(|bdf| location.is_none_or(|id| *bdf == id));
    let bdf = matches.next().ok_or("no matching A7 adapter")?;
    if matches.next().is_some() {
        return Err("multiple A7 adapters found; select one with --device BDF".into());
    }
    live::update(bdf, package)?;
    Ok(format!("Staged release {}. Power the empty adapter off, then hold the eject button while restoring power for bootloader authentication and installation.", package.release()))
}

#[cfg(not(target_os = "linux"))]
fn update(_: &firmware::Package, _: Option<&str>) -> Result<String, String> {
    Err("live firmware staging requires Linux PCI configuration access".into())
}

fn run(args: &[&str]) -> Result<String, String> {
    match args {
        ["--help"] | ["-h"] => Ok(HELP.to_string()),
        ["--version"] => Ok(format!("tomorisdctl {}", env!("CARGO_PKG_VERSION"))),
        [] | ["list"] | ["--json"] | ["list", "--json"] => {
            Ok(output::listing(&adapters()?, args.contains(&"--json")))
        }
        ["firmware", "inspect", path] => {
            let package = firmware::Package::load(path)?;
            Ok(format!("A7 R9 release {}\nPackage SHA-256 {}\nPayload SHA-256 {}\nThe bootloader checks the per-unit authentication tag.",package.release(), firmware::digest(&package.bytes),firmware::digest(package.payload())))
        }
        ["firmware", "simulate", path, "--eeprom", input, "--out", output] => {
            firmware::simulate(&firmware::Package::load(path)?, input, output)?;
            Ok(format!("Staged and verified EEPROM fixture {output}"))
        }
        ["firmware", "update", path] => update(&firmware::Package::load(path)?, None),
        ["firmware", "update", path, "--device", device] => {
            update(&firmware::Package::load(path)?, Some(device))
        }
        _ => Err(HELP.to_string()),
    }
}

fn main() {
    let args: Vec<_> = std::env::args().skip(1).collect();
    let args: Vec<_> = args.iter().map(String::as_str).collect();
    match run(&args) {
        Ok(text) => println!("{text}"),
        Err(err) => {
            eprintln!("tomorisdctl: {err}");
            std::process::exit(1);
        }
    }
}
