//! Verify the signed factory record for the exact unit before live staging.
use serde_json::Value;
use sha2::{Digest, Sha256};
use std::fs::{self, File};
use std::io::{self, Read};
use std::os::unix::fs::{DirBuilderExt, MetadataExt};
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::thread;
use std::time::{Duration, Instant};

const ROOT: &str = "/etc/tomori-a7";
const PROFILE: &str = "r9-m95128-308-30c-word-le-v1";
const GPGV: &str = "/usr/bin/gpgv";

fn hex(s: &str, digits: usize) -> bool {
    s.len() == digits
        && s.bytes()
            .all(|c| c.is_ascii_digit() || (b'a'..=b'f').contains(&c))
}

fn unique_dsn(dsn: &str) -> bool {
    hex(dsn, 16)
        && !matches!(
            dsn,
            "0000000000000000" | "ffffffffffffffff" | "08164896000012d8"
        )
}

// A root-owned file is insufficient if anybody else can replace a parent
// directory. Check every component, including /etc, against the Linux store policy.
fn protected(path: &Path) -> Result<(), String> {
    for item in path.ancestors() {
        let meta = fs::symlink_metadata(item).map_err(|e| {
            format!(
                "Cannot open factory qualification path {}: {e}",
                item.display()
            )
        })?;
        if meta.uid() != 0
            || meta.mode() & 0o022 != 0
            || meta.file_type().is_symlink()
            || (if item == path {
                !meta.is_file()
            } else {
                !meta.is_dir()
            })
        {
            return Err(format!(
                "Factory qualification path is not protected: {}",
                item.display()
            ));
        }
    }
    Ok(())
}

// Any temporary gpgv files and its home are confined to one private directory.
struct Scratch(PathBuf);
impl Scratch {
    fn create() -> io::Result<Self> {
        let mut nonce = [0u8; 16];
        File::open("/dev/urandom")?.read_exact(&mut nonce)?;
        let path =
            Path::new("/tmp").join(format!("tomori-gpgv-{:032x}", u128::from_le_bytes(nonce)));
        fs::DirBuilder::new().mode(0o700).create(&path)?;
        Ok(Self(path))
    }
}
impl Drop for Scratch {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

fn binary_signature(status: &str) -> bool {
    let mut signatures = status
        .lines()
        .filter_map(|s| s.strip_prefix("[GNUPG:] VALIDSIG "));
    matches!(signatures.next(), Some(line) if line.split_ascii_whitespace().nth(8)==Some("00"))
        && signatures.next().is_none()
}

fn verify_signature(gpgv: &Path, keyring: &Path, sig: &Path, bytes: &[u8]) -> Result<(), String> {
    let scratch = Scratch::create().map_err(|e| e.to_string())?;
    let snapshot = scratch.0.join("document");
    let status = scratch.0.join("status");
    fs::write(&snapshot, bytes).map_err(|e| e.to_string())?;
    let mut child = Command::new(gpgv)
        .env_clear()
        .arg("--homedir")
        .arg(&scratch.0)
        .arg("--keyring")
        .arg(keyring)
        .args(["--weak-digest", "SHA1", "--status-fd", "1", "--"])
        .arg(sig)
        .arg("-")
        .stdin(File::open(snapshot).map_err(|e| e.to_string())?)
        .stdout(File::create(&status).map_err(|e| e.to_string())?)
        .stderr(Stdio::null())
        .spawn()
        .map_err(|e| format!("Cannot run the GnuPG verifier {}: {e}", gpgv.display()))?;
    let start = Instant::now();
    loop {
        match child.try_wait() {
            Ok(Some(s)) if s.success() => break,
            Ok(Some(_)) => return Err("Invalid factory OpenPGP signature".into()),
            Ok(None) if start.elapsed() < Duration::from_secs(15) => {
                thread::sleep(Duration::from_millis(10))
            }
            other => {
                let _ = child.kill();
                let _ = child.wait();
                return Err(format!(
                    "Factory signature verifier failed or timed out: {other:?}"
                ));
            }
        }
    }
    let status = fs::read_to_string(status).map_err(|e| e.to_string())?;
    if !binary_signature(&status) {
        return Err("Expected one binary-document factory signature".into());
    }
    Ok(())
}

fn record(
    bytes: &[u8],
    dsn: &str,
    revision: u8,
    subsystem: u32,
) -> Result<(String, String), String> {
    let v: Value = serde_json::from_slice(bytes)
        .map_err(|e| format!("Invalid factory qualification JSON: {e}"))?;
    let ident = &v["identity"];
    let scheme = v.get("identity_scheme");
    let dsn_scheme = scheme.and_then(Value::as_str) == Some("unit-dsn-v1");
    if !unique_dsn(dsn)
        || (scheme.is_some() && !dsn_scheme)
        || v["mapping"] != PROFILE
        || ident.as_object().is_none_or(|i| i.len() != 3)
        || ident["dsn"] != dsn
        || ident["revision"].as_u64() != Some(revision as u64)
        || ident["subsystem"].as_str() != Some(&format!("{subsystem:08x}"))
        || matches!(subsystem as u16, 0 | 0xffff)
        || (subsystem == 0xc00812d8 && !dsn_scheme)
        || v["lot"].as_str().is_none_or(|lot| lot.trim().is_empty())
        || ["autoload_sha256", "bootloader_sha256", "evidence_sha256"]
            .iter()
            .any(|k| !v[k].as_str().is_some_and(|s| hex(s, 64)))
    {
        return Err("Factory qualification does not match this board identity or mapping".into());
    }
    Ok((
        v["autoload_sha256"].as_str().unwrap().into(),
        v["evidence_sha256"].as_str().unwrap().into(),
    ))
}

fn evidence_matches(path: &Path, expected: &str) -> Result<(), String> {
    let mut file = File::open(path).map_err(|e| e.to_string())?;
    let mut hash = Sha256::new();
    let size = io::copy(&mut file, &mut hash).map_err(|e| e.to_string())?;
    if size == 0 || format!("{:x}", hash.finalize()) != expected {
        return Err("Factory capture digest mismatch".into());
    }
    Ok(())
}

pub(crate) fn verify(dsn: &str, revision: u8, subsystem: u32) -> Result<String, String> {
    if !unique_dsn(dsn) {
        return Err("Unprovisioned factory serial".into());
    }
    let root = Path::new(ROOT);
    let profile = root.join("units").join(format!("{dsn}.json"));
    let sig = profile.with_extension("sig");
    let keyring = root.join("field-qualification.gpg");
    for path in [&profile, &sig, &keyring] {
        protected(path)?;
    }
    let bytes = fs::read(profile).map_err(|e| e.to_string())?;
    verify_signature(Path::new(GPGV), &keyring, &sig, &bytes)?;
    let (autoload, digest) = record(&bytes, dsn, revision, subsystem)?;
    let evidence = root.join("evidence").join(&digest);
    protected(&evidence)?;
    evidence_matches(&evidence, &digest)?;
    Ok(autoload)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;
    use std::os::unix::fs::symlink;

    const SERIAL: &str = "0102030405060708";
    fn profile() -> Value {
        json!({"mapping":PROFILE,"identity":{"dsn":SERIAL,"revision":2,"subsystem":"abcd4321"},
            "lot":"R9 test","autoload_sha256":"ab".repeat(32),"bootloader_sha256":"cd".repeat(32),
            "evidence_sha256":"12".repeat(32)})
    }
    #[test]
    fn generic_subsystem_requires_enrolled_unit_scheme() {
        let mut v = profile();
        assert!(record(&serde_json::to_vec(&v).unwrap(), SERIAL, 2, 0xabcd4321).is_ok());
        v["identity"]["subsystem"] = "c00812d8".into();
        assert!(record(&serde_json::to_vec(&v).unwrap(), SERIAL, 2, 0xc00812d8).is_err());
        v["identity_scheme"] = "unit-dsn-v1".into();
        let b = serde_json::to_vec(&v).unwrap();
        assert_eq!(
            record(&b, SERIAL, 2, 0xc00812d8).unwrap().0,
            "ab".repeat(32)
        );
        assert!(record(&b, SERIAL, 1, 0xc00812d8).is_err());
        assert!(record(&b, "1122334455667788", 2, 0xc00812d8).is_err());
        for s in [
            "0000000000000000",
            "ffffffffffffffff",
            "08164896000012d8",
            "../../other.json",
        ] {
            v["identity"]["dsn"] = s.into();
            assert!(record(&serde_json::to_vec(&v).unwrap(), s, 2, 0xc00812d8).is_err());
        }
    }
    #[test]
    fn rejects_incomplete_or_unknown_profile() {
        for (k, value) in [
            ("identity_scheme", json!("other")),
            ("lot", json!(" ")),
            ("evidence_sha256", json!("00")),
            ("mapping", json!("not-qualified")),
        ] {
            let mut v = profile();
            v[k] = value;
            assert!(record(&serde_json::to_vec(&v).unwrap(), SERIAL, 2, 0xabcd4321).is_err());
        }
    }
    #[test]
    fn bounded_content_signature_and_evidence() {
        let line = "[GNUPG:] VALIDSIG ABC 2026-12-01 10 0 4 0 22 8 00 ABC";
        assert!(binary_signature(line));
        assert!(!binary_signature(&line.replace("8 00", "8 01")));
        assert!(!binary_signature(&format!("{line}\n{line}")));
        let dir = Scratch::create().unwrap();
        let path = dir.0.join("sample");
        fs::write(&path, b"sample").unwrap();
        assert!(evidence_matches(&path, &crate::firmware::digest(b"sample")).is_ok());
        assert!(evidence_matches(&path, &crate::firmware::digest(b"other")).is_err());
        fs::write(&path, b"").unwrap();
        assert!(evidence_matches(&path, &crate::firmware::digest(b"")).is_err());
        let link = dir.0.join("link");
        symlink(&path, &link).unwrap();
        assert!(protected(&link).is_err());
        assert!(protected(&path).is_err()); // /tmp is writable by others.
        assert!(verify_signature(&dir.0.join("missing-verifier"), &path, &path, b"{}").is_err());
    }

    // Optional factory-tool integration. The test directory contains document,
    // document.sig (binary), text.sig (text-mode), and trust.gpg (public keys).
    #[test]
    #[ignore]
    fn real_openpgp_fixture() {
        let dir = PathBuf::from(std::env::var_os("TOMORI_TEST_SIGNED_DIR").unwrap());
        let gpgv = std::env::var_os("TOMORI_TEST_GPGV")
            .map(PathBuf::from)
            .unwrap_or_else(|| GPGV.into());
        let key = dir.join("trust.gpg");
        let doc = fs::read(dir.join("document")).unwrap();
        let sig = dir.join("document.sig");
        assert!(verify_signature(&gpgv, &key, &sig, &doc).is_ok());
        assert!(verify_signature(&gpgv, &key, &sig, b"modified").is_err());
        assert!(verify_signature(&gpgv, &key, &dir.join("text.sig"), &doc).is_err());
    }
}
