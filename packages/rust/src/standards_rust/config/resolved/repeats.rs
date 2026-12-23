use rustc_hir::{
    Expr, ExprKind,
    def::{DefKind, Res},
};
use rustc_lexer::{FrontmatterAllowed, TokenKind, tokenize};
use rustc_middle::ty::TypingEnv;
use rustc_span::{BytePos, Span, source_map::SourceMap};

use crate::analysis::Body;

pub(crate) fn array<'tcx>(body: &mut Body<'_, 'tcx>, expr: &'tcx Expr<'tcx>) {
    let ExprKind::Repeat(seed, _) = expr.kind else {
        return;
    };
    if expr.span.from_expansion()
        || seed.span.from_expansion()
        || matches!(seed.kind, ExprKind::ConstBlock(_))
    {
        return;
    }
    if let ExprKind::Path(ref path) = seed.kind
        && matches!(
            body.checked.qpath_res(path, seed.hir_id),
            Res::Def(DefKind::Const | DefKind::AssocConst, _)
        )
    {
        return;
    }
    let tcx = body.analysis.tcx;
    let env = TypingEnv::non_body_analysis(tcx, body.owner);
    if tcx.type_is_copy_modulo_regions(env, body.checked.expr_ty_adjusted(seed))
        && let Some(span) =
            bracket_span(tcx.sess.source_map(), expr.span, seed.span)
    {
        body.record(span, "copy-array-repeat", String::new());
    }
}

fn bracket_span(source: &SourceMap, repeat: Span, seed: Span) -> Option<Span> {
    let prefix = source.span_to_snippet(repeat.with_hi(seed.lo())).ok()?;
    let mut start = repeat.lo();
    for token in tokenize(&prefix, FrontmatterAllowed::No) {
        if token.kind == TokenKind::OpenBracket {
            return Some(repeat.with_lo(start));
        }
        if !matches!(
            token.kind,
            TokenKind::OpenParen
                | TokenKind::Whitespace
                | TokenKind::BlockComment { .. }
                | TokenKind::LineComment { .. }
        ) {
            return None;
        }
        start = start + BytePos(token.len);
    }
    None
}
