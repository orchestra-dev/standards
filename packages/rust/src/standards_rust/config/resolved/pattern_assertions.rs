use std::collections::HashSet;

use rustc_hir::{
    Body, Expr, ExprKind, HirId, LetStmt, LocalSource, Pat, PatKind, StmtKind,
    def::Res,
    intravisit::{self, Visitor},
};
use rustc_lexer::{FrontmatterAllowed, LiteralKind, TokenKind};
use rustc_middle::ty::{TyCtxt, TypeckResults};
use rustc_span::{
    Span, Symbol,
    def_id::DefId,
    hygiene::{ExpnKind, MacroKind},
};

use crate::analysis::{Analysis, PatternAssertion};

pub(crate) fn inspect<'tcx>(
    analysis: &mut Analysis<'tcx>,
    body: &'tcx Body<'tcx>,
    checked: &'tcx TypeckResults<'tcx>,
) {
    if !analysis.tcx.sess.opts.test {
        return;
    }
    let mut scan = PatternAssertions {
        analysis,
        checked,
        used: HashSet::new(),
        candidates: Vec::new(),
    };
    scan.visit_body(body);
    for candidate in scan.candidates {
        if !candidate.bindings.is_disjoint(&scan.used)
            && let Some(statement) = scan.analysis.site(candidate.statement)
            && let Some(panic) = scan.analysis.site(candidate.panic)
        {
            scan.analysis
                .pattern_assertions
                .push(PatternAssertion { statement, panic });
        }
    }
}

struct Candidate {
    statement: Span,
    panic: Span,
    bindings: HashSet<HirId>,
}

struct PatternAssertions<'a, 'tcx> {
    analysis: &'a mut Analysis<'tcx>,
    checked: &'tcx TypeckResults<'tcx>,
    used: HashSet<HirId>,
    candidates: Vec<Candidate>,
}

impl<'tcx> Visitor<'tcx> for PatternAssertions<'_, 'tcx> {
    fn visit_local(&mut self, local: &'tcx LetStmt<'tcx>) {
        if matches!(local.pat.kind, PatKind::Wild)
            && local.els.is_none()
            && let Some(value) = local.init
            && matches!(value.kind, ExprKind::Path(_))
        {
            return;
        }
        if let Some(panic) = direct_panic(self.analysis, local) {
            let mut bindings = Bindings(HashSet::new());
            bindings.visit_pat(local.pat);
            self.candidates.push(Candidate {
                statement: local.span,
                panic,
                bindings: bindings.0,
            });
        }
        intravisit::walk_local(self, local);
    }

    fn visit_expr(&mut self, expr: &'tcx Expr<'tcx>) {
        if !expr.span.from_expansion()
            && let ExprKind::Path(ref path) = expr.kind
            && let Res::Local(binding) =
                self.checked.qpath_res(path, expr.hir_id)
        {
            let _ = self.used.insert(binding);
        }
        intravisit::walk_expr(self, expr);
    }
}

struct Bindings(HashSet<HirId>);

impl<'tcx> Visitor<'tcx> for Bindings {
    fn visit_pat(&mut self, pattern: &'tcx Pat<'tcx>) {
        if let PatKind::Binding(_, id, ..) = pattern.kind
            && !pattern.span.from_expansion()
        {
            let _ = self.0.insert(id);
        }
        intravisit::walk_pat(self, pattern);
    }
}

fn direct_panic(analysis: &Analysis<'_>, local: &LetStmt<'_>) -> Option<Span> {
    if local.span.from_expansion()
        || !matches!(local.source, LocalSource::Normal)
        || matches!(local.pat.kind, PatKind::Binding(_, _, _, None))
    {
        return None;
    }
    let fallback = local.els?;
    if fallback.span.from_expansion() {
        return None;
    }
    let expr = match (fallback.stmts, fallback.expr) {
        ([], Some(expr)) => expr,
        ([statement], None) => match statement.kind {
            StmtKind::Expr(expr) | StmtKind::Semi(expr) => expr,
            StmtKind::Let(_) | StmtKind::Item(_) => return None,
        },
        _ => return None,
    };
    let expansion = expr.span.macro_backtrace().find(|item| {
        matches!(item.kind, ExpnKind::Macro(MacroKind::Bang, _))
            && !item.call_site.from_expansion()
            && matches!(item.macro_def_id, Some(id) if std_panic(analysis.tcx, id))
    })?;
    let panic = expansion.call_site;
    if !fallback.span.contains(panic) {
        return None;
    }
    let source = analysis.tcx.sess.source_map();
    let outer = source.span_to_snippet(fallback.span).ok()?;
    let start = (panic.lo() - fallback.span.lo()).0 as usize;
    let end = (panic.hi() - fallback.span.lo()).0 as usize;
    let prefix = outer.get(..start)?;
    let suffix = outer.get(end..)?;
    let invocation = outer.get(start..end)?;
    let mut tail = tokens(suffix).map(|(kind, _)| kind);
    if !tokens(prefix)
        .map(|(kind, _)| kind)
        .eq([TokenKind::OpenBrace])
        || !match tail.next() {
            Some(TokenKind::Semi) => tail.eq([TokenKind::CloseBrace]),
            Some(TokenKind::CloseBrace) => tail.next().is_none(),
            _ => false,
        }
        || !fixed_message(invocation)
    {
        return None;
    }
    Some(panic)
}

fn std_panic(tcx: TyCtxt<'_>, id: DefId) -> bool {
    !id.is_local()
        && tcx.is_diagnostic_item(Symbol::intern("std_panic_macro"), id)
        && tcx.crate_name(id.krate).as_str() == "std"
        && tcx.used_crate_source(id.krate).paths().any(|path| {
            path.starts_with(tcx.sess.target_tlib_path.dir.as_ref())
        })
}

fn tokens(input: &str) -> impl Iterator<Item = (TokenKind, &str)> {
    let mut offset = 0;
    rustc_lexer::tokenize(input, FrontmatterAllowed::No).filter_map(
        move |token| {
            let start = offset;
            offset += token.len as usize;
            if matches!(
                token.kind,
                TokenKind::Whitespace
                    | TokenKind::LineComment { doc_style: None }
                    | TokenKind::BlockComment {
                        doc_style: None,
                        terminated: true,
                    }
            ) {
                None
            } else {
                Some((token.kind, &input[start..offset]))
            }
        },
    )
}

fn fixed_message(invocation: &str) -> bool {
    let mut members =
        tokens(invocation).skip_while(|(kind, _)| *kind != TokenKind::Bang);
    let _ = members.next();
    let delimiter = match members.next() {
        Some((TokenKind::OpenParen, _)) => TokenKind::CloseParen,
        Some((TokenKind::OpenBracket, _)) => TokenKind::CloseBracket,
        Some((TokenKind::OpenBrace, _)) => TokenKind::CloseBrace,
        _ => return false,
    };
    let Some((TokenKind::Literal { kind, suffix_start }, text)) =
        members.next()
    else {
        return false;
    };
    if suffix_start as usize != text.len() || !descriptive(kind, text) {
        return false;
    }
    let next = match members.next() {
        Some((TokenKind::Comma, _)) => members.next(),
        other => other,
    };
    matches!(next, Some((end, _)) if end == delimiter)
        && members.next().is_none()
}

fn descriptive(kind: LiteralKind, text: &str) -> bool {
    use rustc_ast::{LitKind, token};

    let (literal, value) = if kind == (LiteralKind::Str { terminated: true }) {
        (token::Str, &text[1..text.len() - 1])
    } else if let LiteralKind::RawStr {
        n_hashes: Some(hashes),
    } = kind
    {
        let delimiters = usize::from(hashes) + 1;
        (
            token::StrRaw(hashes),
            &text[delimiters + 1..text.len() - delimiters],
        )
    } else {
        return false;
    };
    let Ok(LitKind::Str(message, _)) = LitKind::from_token_lit(
        token::Lit::new(literal, Symbol::intern(value), None),
    ) else {
        return false;
    };
    !message.as_str().contains(['{', '}'])
        && message.as_str().chars().any(char::is_alphabetic)
}
