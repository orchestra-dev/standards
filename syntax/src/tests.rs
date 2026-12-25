use super::{Policy, Result, Selection, Source, scan};
use ast_grep_language::SupportLang;
use serde::Deserialize;
use std::collections::BTreeMap;

#[derive(Deserialize)]
struct Finding {
    #[serde(rename = "ruleId")]
    rule_id: String,
    message: String,
}

#[derive(Deserialize)]
struct Output {
    applied: Vec<String>,
    rules: Vec<String>,
    syntax: String,
    findings: Vec<Finding>,
}

const DEBUG: &str = "id: debug\nlanguage: python\nmessage: remove debug\nseverity: error\nrule:\n  pattern: print($A)\nfiles: ['src/**']";
const ITEM: &str = "id: item\nlanguage: python\nrule:\n  kind: module";

fn policy(item: &str) -> Policy {
    Policy {
        grammar: SupportLang::Python,
        selection: Selection::Rules,
        rules: BTreeMap::from([
            ("debug".into(), DEBUG.into()),
            ("item".into(), item.into()),
        ]),
        utilities: Vec::new(),
    }
}

fn evaluate(request: &Policy, path: &str, text: &str) -> Result<Output> {
    let file = Source {
        path: path.into(),
        text: text.into(),
    };
    Ok(serde_json::from_slice(&file.evaluate(request)?)?)
}

#[test]
fn matches_only_the_selected_rules_and_paths() -> Result<()> {
    let regular = policy(ITEM);
    let report = evaluate(&regular, "src/a.pyw", "print(42)")?;
    assert_eq!(report.rules, ["debug"]);
    assert_eq!(report.applied, ["debug"]);
    let [diagnostic] = report.findings.as_slice() else {
        return Err("expected one diagnostic".into());
    };
    assert_eq!(diagnostic.message, "remove debug");
    assert_eq!(report.syntax, "parsed");
    let elsewhere = evaluate(&regular, "test/a.py", "print(42)")?;
    assert_eq!(elsewhere.applied, Vec::<String>::new());
    assert!(elsewhere.findings.is_empty());
    let items = Policy {
        selection: Selection::Items,
        ..regular
    };
    let item = evaluate(&items, "src/a.py", "print(42)")?;
    assert_eq!(item.rules, ["item"]);
    let [binding] = item.findings.as_slice() else {
        return Err("expected a named item".into());
    };
    assert_eq!(binding.rule_id, "item");
    Ok(())
}

#[test]
fn distinguishes_empty_recovered_and_suppressed_input() -> Result<()> {
    let regular = policy(ITEM);
    let empty = evaluate(&regular, "src/app.py", "")?;
    assert_eq!(empty.applied, Vec::<String>::new());
    let recovered = evaluate(&regular, "src/app.py", "def broken(")?;
    assert_eq!(recovered.syntax, "recovered");
    let suppressed =
        evaluate(&regular, "src/app.py", "# ast-grep-ignore: debug\nprint(1)")?;
    assert!(suppressed.findings.is_empty());
    Ok(())
}

#[test]
fn only_recognizes_lazy_modifiers_on_import_statements() -> Result<()> {
    let path = "src/a.py";
    let regular = policy(ITEM);
    for text in ["lazy import x", "lazy from x import y"] {
        let valid = evaluate(&regular, path, text)?;
        assert_eq!(valid.syntax, "lazyimports");
    }
    for text in [
        "lazy import x\ndef f(",
        "maybe from x import y",
        "lazy import",
    ] {
        let other = evaluate(&regular, path, text)?;
        assert_eq!(other.syntax, "recovered");
    }
    Ok(())
}

#[test]
fn validates_the_entire_registry_before_selecting_rules() {
    for bad in [
        "id: other\nlanguage: python\nrule: {kind: module}",
        "id: item\nlanguage: rust\nrule: {kind: identifier}",
        "id: item\nlanguage: python\nseverity: off\nrule: {kind: module}",
        "id: item\nlanguage: python\nrule: {kind: module}\n---\nid: b\nlanguage: python\nrule: {kind: module}",
        "id: [",
    ] {
        assert!(evaluate(&policy(bad), "src/a.py", "pass").is_err());
    }
}

#[test]
fn a_truncated_request_never_enters_the_scanner() {
    assert!(scan(&[]).is_err());
    assert!(scan(&[0, 0, 0, 3, b'{', b'}']).is_err());
    assert!(scan(&[0, 0, 0, 2, b'{', b'}']).is_err());
}
