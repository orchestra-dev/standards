use ast_grep_config::{
    CombinedScan, DeserializeEnv, GlobalRules, Metadata, RuleCollection,
    RuleConfig, Severity, from_str, from_yaml_string,
};
use ast_grep_core::tree_sitter::StrDoc;
use ast_grep_core::{AstGrep, Language, NodeMatch, Position};
use ast_grep_language::SupportLang;
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;
use std::error::Error;
use std::path::Path;
use wasm_minimal_protocol::{initiate_protocol, wasm_func};

initiate_protocol!();

#[cfg(test)]
mod tests;

type Result<T> = std::result::Result<T, Box<dyn Error>>;
type Rule = RuleConfig<SupportLang>;
type Document = StrDoc<SupportLang>;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Policy {
    grammar: SupportLang,
    selection: Selection,
    rules: BTreeMap<String, String>,
    utilities: Vec<String>,
}

#[derive(Deserialize)]
#[serde(rename_all = "lowercase")]
enum Selection {
    Rules,
    Items,
}

impl Selection {
    fn includes(&self, rule: &Rule) -> bool {
        match self {
            Self::Items => rule.id == "item",
            Self::Rules => rule.id != "item",
        }
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Source {
    path: String,
    text: String,
}

#[derive(Serialize)]
#[serde(rename_all = "lowercase")]
enum Syntax {
    Parsed,
    LazyImports,
    Recovered,
}

fn syntax(tree: &AstGrep<Document>) -> Syntax {
    let root = tree.root();
    if !root.get_inner_node().has_error() {
        return Syntax::Parsed;
    }
    if *tree.lang() != SupportLang::Python {
        return Syntax::Recovered;
    }
    let mut modifiers = 0;
    for node in root.dfs() {
        let part = node.get_inner_node();
        if part.is_missing() {
            return Syntax::Recovered;
        }
        if !part.is_error() {
            continue;
        }
        let Some(import) = part.next_sibling() else {
            return Syntax::Recovered;
        };
        if node.text() != "lazy"
            || part.end_position().row != import.start_position().row
            || !matches!(
                import.kind(),
                "import_statement" | "import_from_statement"
            )
        {
            return Syntax::Recovered;
        }
        modifiers += 1;
    }
    if modifiers > 0 {
        Syntax::LazyImports
    } else {
        Syntax::Recovered
    }
}

#[derive(Serialize)]
struct Report<'a> {
    path: &'a str,
    language: SupportLang,
    rules: Vec<&'a str>,
    applied: Vec<&'a str>,
    syntax: Syntax,
    findings: Vec<Finding<'a>>,
}

#[derive(Serialize)]
struct Point {
    line: usize,
    column: usize,
}

#[derive(Serialize)]
struct Span {
    start: Point,
    end: Point,
}

#[derive(Serialize)]
struct Capture {
    text: String,
}

#[derive(Serialize)]
struct Variables {
    single: BTreeMap<&'static str, Capture>,
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct Finding<'a> {
    file: &'a str,
    rule_id: &'a str,
    message: String,
    note: &'a Option<String>,
    severity: &'a Severity,
    range: Span,
    meta_variables: Variables,
    #[serde(skip_serializing_if = "Option::is_none")]
    metadata: Option<&'a Metadata>,
}

fn point(position: &Position, node: &NodeMatch<Document>) -> Point {
    Point {
        line: position.line(),
        column: position.column(node),
    }
}

fn variables(node: &NodeMatch<Document>) -> Variables {
    let capture = |name| {
        node.get_env().get_match(name).map(|matched| {
            (
                name,
                Capture {
                    text: matched.text().into_owned(),
                },
            )
        })
    };
    Variables {
        single: ["MACRO", "NAME"].into_iter().filter_map(capture).collect(),
    }
}

fn finding<'a>(
    file: &'a str,
    rule: &'a Rule,
    node: &NodeMatch<Document>,
) -> Finding<'a> {
    Finding {
        file,
        rule_id: &rule.id,
        message: rule.get_message(node),
        note: &rule.note,
        severity: &rule.severity,
        range: Span {
            start: point(&node.start_pos(), node),
            end: point(&node.end_pos(), node),
        },
        meta_variables: variables(node),
        metadata: rule.metadata.as_ref(),
    }
}

fn parse_rule(
    id: &str,
    text: &str,
    globals: &GlobalRules,
    grammar: SupportLang,
) -> Result<Rule> {
    let rules = from_yaml_string::<SupportLang>(text, globals)?;
    let [rule]: [Rule; 1] =
        rules.try_into().map_err(|_| "expected one rule per file")?;
    if rule.id == id
        && rule.language == grammar
        && !matches!(rule.severity, Severity::Off)
    {
        Ok(rule)
    } else {
        Err("expected an enabled rule with the declared id and language".into())
    }
}

impl Policy {
    fn compile(&self) -> Result<RuleCollection<SupportLang>> {
        let utilities = self
            .utilities
            .iter()
            .map(|source| from_str(source))
            .collect::<std::result::Result<Vec<_>, _>>()?;
        let globals =
            DeserializeEnv::<SupportLang>::parse_global_utils(utilities)?;
        let rules = self
            .rules
            .iter()
            .map(|(id, text)| parse_rule(id, text, &globals, self.grammar))
            .collect::<Result<Vec<_>>>()?;
        let selected = rules
            .into_iter()
            .filter(|rule| self.selection.includes(rule))
            .collect();
        let registry = RuleCollection::try_new(selected)?;
        if registry.total_rule_count() == 0 {
            return Err("no rules selected".into());
        }
        Ok(registry)
    }
}

impl Source {
    fn language(&self) -> Result<SupportLang> {
        match Path::new(&self.path)
            .extension()
            .and_then(|ext| ext.to_str())
        {
            Some("pyw") => Ok(SupportLang::Python),
            _ => SupportLang::from_path(&self.path)
                .ok_or_else(|| "unknown language".into()),
        }
    }

    fn evaluate(&self, policy: &Policy) -> Result<Vec<u8>> {
        let rules = policy.compile()?;
        let language = self.language()?;
        if self.text.len() > 3_000_000 && self.text.lines().count() > 200_000 {
            return Err("file exceeds the ast-grep input limit".into());
        }
        let tree = AstGrep::try_new(&self.text, language)?;
        let syntax = syntax(&tree);
        let active = if self.text.is_empty() {
            Vec::new()
        } else {
            rules.get_rule_from_lang(Path::new(&self.path), language)
        };
        let applied = active.iter().map(|rule| rule.id.as_str()).collect();
        let combined = CombinedScan::new(active);
        let mut found = combined.scan(&tree, false);
        found.matches.sort_unstable_by_key(|(rule, _)| &rule.id);
        let findings = found
            .matches
            .iter()
            .flat_map(|(rule, nodes)| {
                nodes
                    .iter()
                    .map(move |node| finding(&self.path, rule, node))
            })
            .collect();
        let report = Report {
            path: &self.path,
            language,
            rules: policy
                .rules
                .keys()
                .filter_map(|id| rules.get_rule(id))
                .map(|rule| rule.id.as_str())
                .collect(),
            applied,
            syntax,
            findings,
        };
        Ok(serde_json::to_vec(&report)?)
    }
}

#[wasm_func]
pub fn scan(input: &[u8]) -> Result<Vec<u8>> {
    let (header, body) = input
        .split_first_chunk::<4>()
        .ok_or("missing policy length")?;
    let size = usize::try_from(u32::from_be_bytes(*header))?;
    let (policy, source) =
        body.split_at_checked(size).ok_or("truncated policy")?;
    let request = serde_json::from_slice(policy)?;
    let file: Source = serde_json::from_slice(source)?;
    file.evaluate(&request)
}
