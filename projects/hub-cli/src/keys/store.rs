use crate::sessions::{locate, lock_directory, replace_locked};
use fleet_cli_core::{Failure, Input};
use serde::{Deserialize, Serialize};
use std::{
    collections::BTreeMap,
    fs, io,
    path::{Path, PathBuf},
};

#[derive(Serialize, Deserialize)]
pub(crate) struct Installed {
    #[serde(skip)]
    pub tenant: String,
    pub key_id: String,
    pub name: String,
    pub value: String,
    pub expires_at: String,
}

type Store = BTreeMap<String, BTreeMap<String, Installed>>;

fn path(i: &Input) -> Option<PathBuf> {
    locate(|name| i.os_var(name).map(PathBuf::from))
        .0
        .map(|p| p.with_file_name("keys.json"))
}

fn read(path: &Path) -> Result<Store, Failure> {
    let error = || Failure::local(format!("cannot read {}", path.display()));
    for (p, directory) in [(path.parent().unwrap(), true), (path, false)] {
        match p.symlink_metadata() {
            Ok(m) if if directory { m.is_dir() } else { m.is_file() } => (),
            Err(e) if e.kind() == io::ErrorKind::NotFound => return Ok(Store::new()),
            _ => return Err(error()),
        }
    }
    serde_json::from_slice(&fs::read(path).map_err(|_| error())?).map_err(|_| error())
}

pub(crate) fn installed(i: &Input, base: &str) -> Result<Vec<Installed>, Failure> {
    let Some(path) = path(i) else {
        return Ok(vec![]);
    };
    Ok(read(&path)?
        .remove(base.trim_end_matches('/'))
        .unwrap_or_default()
        .into_iter()
        .map(|(tenant, key)| Installed { tenant, ..key })
        .collect())
}

pub(crate) fn update(i: &Input, base: &str, key: Option<Installed>) -> Result<String, Failure> {
    let path = path(i).ok_or_else(|| Failure::local("cannot locate the state directory"))?;
    let _lock = lock_directory(&path)?;
    let mut store = read(&path)?;
    let base = base.trim_end_matches('/');
    let keys = store.entry(base.to_owned()).or_default();
    let name = if let Some(key) = key {
        let name = key.name.clone();
        keys.insert(key.tenant.clone(), key);
        name
    } else {
        let mut matches = keys.iter().filter(|(tenant, k)| {
            i.arg("tenant").is_none_or(|t| t == tenant.as_str())
                && i.arg("key").is_none_or(|q| q == k.name || q == k.key_id)
        });
        let Some((tenant, _)) = matches.next() else {
            return Err(Failure::local("no matching installed key"));
        };
        if matches.next().is_some() {
            return Err(Failure::usage(
                "more than one installed key matches; specify --tenant",
            ));
        }
        let tenant = tenant.clone();
        let name = keys.remove(&tenant).unwrap().name;
        if keys.is_empty() {
            store.remove(base);
        }
        name
    };
    replace_locked(&path, &store)?;
    Ok(name)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::fs::PermissionsExt;

    #[test]
    fn private_modes_and_failed_serialization_preserves_previous_file() {
        let dir = std::env::temp_dir().join(format!("keys-{:x}", rand::random::<u128>()));
        let path = dir.join("keys.json");
        let _lock = lock_directory(&path).unwrap();
        replace_locked(&path, &Store::new()).unwrap();
        assert_eq!(
            fs::metadata(&dir).unwrap().permissions().mode() & 0o777,
            0o700
        );
        assert_eq!(
            fs::metadata(&path).unwrap().permissions().mode() & 0o777,
            0o600
        );
        let invalid = BTreeMap::from([((1, 2), "invalid JSON map key")]);
        assert!(replace_locked(&path, &invalid).is_err());
        assert_eq!(fs::read(&path).unwrap(), b"{}");
        assert_eq!(fs::read_dir(&dir).unwrap().count(), 1);
        fs::remove_dir_all(dir).unwrap();
    }
}
