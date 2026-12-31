//! Reads a definition and puts the text of its instructions file in place of the path.
use crate::settings;
use fleet_cli_core::{
    Failure,
    codec::{self, CodecError},
};
use fleet_cli_domain::config::Format;
use serde_json::Value;
use std::{
    fs::{self, File},
    io::{self, Read},
    os::unix::fs::MetadataExt,
    path::{Component, Path},
};

const KEY: &str = "instructions";

pub(super) fn from_file(path: &Path) -> Result<Value, Failure> {
    let shown = path.display().to_string();
    let extension = path.extension().and_then(|e| e.to_str());
    let format = extension
        .and_then(Format::from_extension)
        .filter(|f| *f != Format::Toml)
        .ok_or_else(|| {
            Failure::usage(format!(
                "{shown}: unknown extension\u{1e}use one of .yaml, .yml, .json\u{1f}"
            ))
        })?;
    let bytes = fs::read(path).map_err(|e| Failure::local(format!("{shown}: {e}")))?;
    let mut doc = codec::decode(&bytes, format).map_err(|e| refusal(&shown, &e))?;
    // A bare file name has an empty parent, which names no folder.
    let folder = path
        .parent()
        .filter(|p| !p.as_os_str().is_empty())
        .unwrap_or(Path::new("."));
    if let Some(value) = doc[KEY].as_str()
        && !is_marked_text(&bytes)
        && (reads_as_path(value) || names_a_file(folder, value))
    {
        let text = beside(folder, value.trim())
            .map_err(|why| Failure::local(format!("{shown}: {KEY}: {why}")))?;
        doc[KEY] = Value::String(text);
    }
    Ok(doc)
}

pub(super) fn from_stdin(text: &str) -> Result<Value, Failure> {
    let doc =
        codec::decode(text.as_bytes(), Format::Yaml).map_err(|e| refusal("standard input", &e))?;
    if let Some(value) = doc[KEY].as_str()
        && !is_marked_text(text.as_bytes())
        && reads_as_path(value)
    {
        return Err(Failure::local(format!(
            "standard input: {KEY}: '{}' is a path, and a definition on standard input holds its instructions as text\u{1e}apply the definition's file instead\u{1f}",
            value.trim()
        )));
    }
    Ok(doc)
}

fn refusal(file: &str, error: &CodecError) -> Failure {
    match error {
        CodecError::NotMapping => Failure::local(format!("{file}: expected a mapping of keys")),
        other => settings::refusal(file, other),
    }
}

/// Whether the instructions are written as text and never a path: a YAML block, or a scalar tagged `!!str`, as
/// `get --yaml` writes them.
fn is_marked_text(source: &[u8]) -> bool {
    let marked = |value: &[u8]| {
        [&b"|"[..], b">", b"!!str "]
            .iter()
            .any(|mark| value.trim_ascii_start().starts_with(mark))
    };
    let mut start = 0;
    source.split_inclusive(|b| *b == b'\n').any(|line| {
        let at = start;
        start += line.len();
        line.strip_prefix(b"instructions:").is_some_and(marked) && holds_the_key(source, at)
    })
}

/// Whether the line at `at` begins a key of the document's root: a key put there in its place is one. Whatever the text
/// before leaves open does not decode, and a document giving a root key twice is refused, so the line's value stands.
fn holds_the_key(source: &[u8], at: usize) -> bool {
    let probed = [&source[..at], b"probe-of-the-root: 0\n"].concat();
    codec::decode(&probed, Format::Yaml).is_ok_and(|doc| doc.get("probe-of-the-root").is_some())
}

/// The one line `value` holds between its surrounding blanks, if it is one.
fn one_line(value: &str) -> Option<&str> {
    Some(value.trim()).filter(|v| !v.is_empty() && !v.contains(['\n', '\r']))
}

/// One line that starts as a path does or climbs with `..`, or a single word holding a slash or an extension.
fn reads_as_path(value: &str) -> bool {
    let Some(value) = one_line(value) else {
        return false;
    };
    let extended = value
        .rsplit_once('.')
        .is_some_and(|(_, end)| !end.is_empty());
    ["./", "../", "/", "~/"]
        .iter()
        .any(|start| value.starts_with(start))
        || value.split('/').any(|part| matches!(part, "." | ".."))
        || !value.contains(char::is_whitespace) && (value.contains(['/', '\\']) || extended)
}

/// Whether one line that does not read as a path is still the name of something in the folder.
fn names_a_file(folder: &Path, value: &str) -> bool {
    let Some(value) = one_line(value) else {
        return false;
    };
    match folder.join(value).symlink_metadata() {
        Ok(_) => true,
        Err(e) => e.kind() == io::ErrorKind::PermissionDenied,
    }
}

/// The text of the file `reference` names. One outside `folder` is refused before it is opened.
fn beside(folder: &Path, reference: &str) -> Result<String, String> {
    let outside =
        || format!("'{reference}' is outside the definition's folder, so it was not read");
    let failed = |e: io::Error| format!("'{reference}': {e}");
    if Path::new(reference).is_absolute() {
        return Err(format!(
            "'{reference}' is not relative to the definition's folder, so it was not read"
        ));
    }
    if climbs_out(Path::new(reference)) {
        return Err(outside());
    }
    let folder = folder.canonicalize().map_err(failed)?;
    let target = folder.join(reference).canonicalize().map_err(failed)?;
    if !target.starts_with(&folder) {
        return Err(outside());
    }
    // Opening a pipe would wait for its writer.
    let checked = target.symlink_metadata().map_err(failed)?;
    if !checked.is_file() {
        return Err(format!("'{reference}' is not a file"));
    }
    let mut file = File::open(&target).map_err(failed)?;
    // A link swapped in since the check opens another file: read nothing from it.
    let opened = file.metadata().map_err(failed)?;
    if (opened.dev(), opened.ino()) != (checked.dev(), checked.ino()) {
        return Err(format!("'{reference}' changed while it was being read"));
    }
    let mut text = String::new();
    file.read_to_string(&mut text).map_err(failed)?;
    Ok(text)
}

/// Whether the path leaves its folder as written, whatever is on disk.
fn climbs_out(path: &Path) -> bool {
    let mut depth = 0usize;
    for part in path.components() {
        match part {
            Component::CurDir => {}
            Component::Normal(_) => depth += 1,
            Component::ParentDir if depth > 0 => depth -= 1,
            _ => return true,
        }
    }
    false
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::fs::{PermissionsExt, symlink};
    use std::path::PathBuf;

    const SECRET: &str = "never sent";

    /// `<root>/secret.md` cannot be read, and `<root>/folder` is where the definition lies.
    fn folder() -> PathBuf {
        let root =
            std::env::temp_dir().join(format!("hub-sentinel-{:032x}", rand::random::<u128>()));
        fs::create_dir_all(root.join("folder/sub")).unwrap();
        let secret = root.join("secret.md");
        fs::write(&secret, SECRET).unwrap();
        fs::set_permissions(&secret, fs::Permissions::from_mode(0o000)).unwrap();
        root.join("folder")
    }

    fn load(folder: &Path, instructions: &str) -> Result<Value, String> {
        let file = folder.join("gardener.json");
        let doc = serde_json::json!({"name": "gardener", KEY: instructions});
        fs::write(&file, doc.to_string()).unwrap();
        from_file(&file).map_err(Failure::message)
    }

    fn refused_outside(folder: &Path, instructions: &str) {
        let error = load(folder, instructions).unwrap_err();
        assert!(
            error.contains("the definition's folder, so it was not read"),
            "{instructions}: {error}"
        );
    }

    #[test]
    fn a_path_in_the_folder_becomes_the_files_text() {
        let folder = folder();
        for name in ["gardener.md", "sub/deep.md", "NOTES", "two words.md"] {
            fs::write(folder.join(name), format!("Tend {name}.\n")).unwrap();
            for spelling in [name.to_owned(), format!("./{name}"), format!("{name}\n")] {
                let doc = load(&folder, &spelling).unwrap();
                assert_eq!(doc[KEY], format!("Tend {name}.\n"), "{spelling}");
            }
        }
        assert_eq!(
            load(&folder, "sub/../gardener.md").unwrap()[KEY],
            "Tend gardener.md.\n"
        );
    }

    #[test]
    fn text_is_sent_as_it_stands() {
        let folder = folder();
        for text in [
            "Tend the garden.",
            "Tidy.",
            "Follow AGENTS.md",
            "./gardener.md\nis one line of several\n",
        ] {
            assert_eq!(load(&folder, text).unwrap()[KEY], text);
        }
    }

    #[test]
    fn a_path_that_leaves_the_folder_is_refused_before_it_is_looked_up() {
        let folder = folder();
        let absolute = folder.join("../secret.md").display().to_string();
        let inside = folder.join("gardener.json").display().to_string();
        for path in [
            "../secret.md",
            "./../secret.md",
            "./sub/../../secret.md",
            "missing/../../secret.md",
            "../missing.md",
            "../my secret notes",
            "..",
            &absolute,
            &inside,
            "/missing.md",
        ] {
            refused_outside(&folder, path);
        }
    }

    #[test]
    fn a_link_that_leaves_the_folder_is_refused_unread() {
        let folder = folder();
        symlink("../secret.md", folder.join("file.md")).unwrap();
        symlink("../secret.md", folder.join("plain")).unwrap();
        symlink("..", folder.join("up")).unwrap();
        symlink("file.md", folder.join("twice.md")).unwrap();
        for path in [
            "./file.md",
            "plain",
            "up/secret.md",
            "sub/../up/secret.md",
            "twice.md",
        ] {
            refused_outside(&folder, path);
        }
    }

    #[test]
    fn a_link_that_stays_in_the_folder_is_read() {
        let folder = folder();
        fs::write(folder.join("gardener.md"), "Tend.\n").unwrap();
        symlink("../gardener.md", folder.join("sub/link.md")).unwrap();
        assert_eq!(load(&folder, "sub/link.md").unwrap()[KEY], "Tend.\n");
    }

    #[test]
    fn a_path_to_no_readable_file_is_refused() {
        let folder = folder();
        for (path, why) in [
            ("missing.md", "No such file"),
            ("./missing", "No such file"),
            ("~/missing.md", "No such file"),
            ("./sub", "is not a file"),
            (".", "is not a file"),
        ] {
            let error = load(&folder, path).unwrap_err();
            assert!(error.contains(why), "{path}: {error}");
        }
    }

    #[test]
    fn standard_input_holds_its_instructions_as_text() {
        let doc = from_stdin("name: gardener\ninstructions: |\n  Tend.\n  Rest.\n").unwrap();
        assert_eq!(doc[KEY], "Tend.\nRest.\n");
        for path in ["./gardener.md", "gardener.md", "/etc/hosts", "../secret.md"] {
            let error = from_stdin(&format!("instructions: {path}\n"))
                .unwrap_err()
                .message();
            assert!(error.contains("is a path"), "{path}: {error}");
        }
    }

    #[test]
    fn marked_text_is_text_whatever_it_reads_as() {
        let folder = folder();
        fs::write(folder.join("notes.md"), "Not this.\n").unwrap();
        let file = folder.join("back.yaml");
        for text in [
            "/garden now",
            "Tidy/triage",
            "./run.sh",
            "../secret.md",
            "notes.md",
        ] {
            for block in ["|-", ">-"] {
                let yaml = format!("name: gardener\ninstructions: {block}\n  {text}\n");
                assert_eq!(from_stdin(&yaml).unwrap()[KEY], text);
                fs::write(&file, yaml).unwrap();
                assert_eq!(from_file(&file).unwrap()[KEY], text);
            }
        }
        // The hub quotes and tags what no block can hold.
        for quoted in [r"\t./run.sh", r"../run.sh\a", r"./run.sh\r\n"] {
            let tagged = format!("instructions: !!str \"{quoted}\"\n");
            assert!(from_stdin(&tagged).is_ok(), "{quoted}");
        }
    }

    fn refused_everywhere(folder: &Path, yaml: &str) {
        let file = folder.join("odd.yaml");
        fs::write(&file, yaml).unwrap();
        let error = from_file(&file).unwrap_err().message();
        assert!(error.contains("so it was not read"), "{yaml}: {error}");
        let error = from_stdin(yaml).unwrap_err().message();
        assert!(error.contains("is a path"), "{yaml}: {error}");
    }

    #[test]
    fn a_line_inside_another_value_marks_nothing_as_text() {
        let folder = folder();
        let path = "instructions: ../secret.md\n";
        for mark in ["|", ">-", "!!str x"] {
            for other in [
                format!("model: [\"advanced\ninstructions: {mark}\"]\n"),
                format!("model: ['advanced\n\ninstructions: {mark}']\n"),
                format!("effort: \"high\r\ninstructions: {mark}\"\r\n"),
            ] {
                refused_everywhere(&folder, &format!("{other}{path}"));
                refused_everywhere(&folder, &format!("{path}{other}"));
            }
        }
        for alias in [
            "model: [? &k\ninstructions: !!str a]\n*k : ../secret.md\n",
            "model: {? &k\ninstructions: !!str a}\n? *k\n: ../secret.md\n",
        ] {
            refused_everywhere(&folder, alias);
        }
        refused_everywhere(
            &folder,
            "\"instructions\": \"../secret.md\"\nprobe-of-the-root: x\n",
        );
    }

    #[test]
    fn blanks_around_a_path_leave_it_a_path() {
        let folder = folder();
        for path in [r"\n../secret.md", r"\t../secret.md\t", r"../secret.md\r\n"] {
            refused_everywhere(&folder, &format!("instructions: \"{path}\"\n"));
            refused_everywhere(&folder, &format!("{{\"instructions\": \"{path}\"}}\n"));
        }
    }

    #[test]
    fn a_definition_of_another_format_is_refused() {
        let file = folder().join("gardener.toml");
        assert!(matches!(from_file(&file), Err(Failure::Usage(_))));
    }
}
