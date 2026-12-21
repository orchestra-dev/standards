use std::collections::BTreeSet;

use rustc_ast::LitKind;
use rustc_hir::{
    Arm, Expr, ExprKind, MatchSource, Pat, PatKind, UnOp,
    def::{DefKind, Res},
};
use rustc_middle::ty::{self, AdtDef, Ty, TyCtxt, TypeckResults};
use rustc_span::{Span, Symbol, sym};

use crate::analysis::Body;
use crate::enums::{
    grouped, location, parameter_match, pattern_variant, unit_enum, variant,
};

enum Cases<'tcx> {
    Plain(AdtDef<'tcx>),
    Optional(AdtDef<'tcx>),
}

impl<'tcx> Cases<'tcx> {
    fn recognized(tcx: TyCtxt<'tcx>, ty: Ty<'tcx>) -> Option<Self> {
        let ty::Adt(owner, args) = *ty.peel_refs().kind() else {
            return None;
        };
        let cases = if tcx.is_diagnostic_item(sym::Option, owner.did()) {
            Self::Optional(unit_enum(args.type_at(0))?)
        } else {
            Self::Plain(unit_enum(ty.peel_refs())?)
        };
        let repr = cases.definition().repr();
        if repr.c() || repr.int.is_some() {
            return None;
        }
        Some(cases)
    }

    const fn definition(&self) -> AdtDef<'tcx> {
        match *self {
            Self::Plain(adt) | Self::Optional(adt) => adt,
        }
    }

    fn count(&self) -> usize {
        let count = self.definition().variants().len();
        match self {
            Self::Plain(_) => count,
            Self::Optional(_) => count + 1,
        }
    }

    fn kind(&self, tcx: TyCtxt<'tcx>) -> String {
        let name = tcx.item_name(self.definition().did());
        match self {
            Self::Plain(_) => format!("`{name}`"),
            Self::Optional(_) => {
                format!("`Option<{name}>` with -1 for absence")
            }
        }
    }
}

fn nonnegative(expr: &Expr<'_>) -> Option<u128> {
    if let ExprKind::Lit(literal) = grouped(expr).kind
        && let LitKind::Int(value, _) = literal.node
    {
        return Some(value.get());
    }
    None
}

struct Match<'tcx> {
    tcx: TyCtxt<'tcx>,
    checked: &'tcx TypeckResults<'tcx>,
    cases: Cases<'tcx>,
}

impl Match<'_> {
    fn case(&self, pattern: &Pat<'_>) -> Option<Symbol> {
        let inner = match self.cases {
            Cases::Plain(_) => pattern,
            Cases::Optional(_) => self.present(pattern)?,
        };
        variant(
            self.tcx,
            self.cases.definition(),
            pattern_variant(self.checked, inner)?,
        )
    }

    fn present<'a>(&self, pattern: &'a Pat<'a>) -> Option<&'a Pat<'a>> {
        let PatKind::TupleStruct(ref path, [inner], _) = pattern.kind else {
            return None;
        };
        let Res::Def(DefKind::Ctor(..), ctor) =
            self.checked.qpath_res(path, pattern.hir_id)
        else {
            return None;
        };
        if self.tcx.opt_parent(ctor)
            == self.tcx.lang_items().option_some_variant()
        {
            return Some(inner);
        }
        None
    }

    fn absent(&self, arm: &Arm<'_>) -> bool {
        matches!(self.cases, Cases::Optional(_))
            && matches!(pattern_variant(self.checked, arm.pat), Some(Res::Def(DefKind::Ctor(..), ctor)) if self.tcx.opt_parent(ctor) == self.tcx.lang_items().option_none_variant())
            && matches!(grouped(arm.body).kind, ExprKind::Unary(UnOp::Neg, operand) if nonnegative(operand) == Some(1))
    }
}

fn numbered(mapping: &Match<'_>, arms: &[Arm<'_>]) -> Option<()> {
    if arms.len() < 3 || mapping.cases.count() != arms.len() {
        return None;
    }
    let mut names = BTreeSet::new();
    let mut codes = BTreeSet::new();
    for arm in arms {
        if arm.guard.is_some() {
            return None;
        }
        if mapping.absent(arm) {
            continue;
        }
        let name = mapping.case(arm.pat)?;
        let code = nonnegative(arm.body)?;
        if !names.insert(name) || !codes.insert(code) {
            return None;
        }
    }
    let count = mapping.cases.definition().variants().len();
    if names.len() == count && codes.into_iter().eq(0..count as u128) {
        return Some(());
    }
    None
}

fn encoding<'tcx>(
    tcx: TyCtxt<'tcx>,
    checked: &'tcx TypeckResults<'tcx>,
    expr: &'tcx Expr<'tcx>,
) -> Option<(Span, String)> {
    let ExprKind::Match(input, arms, MatchSource::Normal) = expr.kind else {
        return None;
    };
    let cases = Cases::recognized(tcx, checked.expr_ty(input))?;
    let mapping = Match {
        tcx,
        checked,
        cases,
    };
    numbered(&mapping, arms)?;
    Some((expr.span, mapping.cases.kind(tcx)))
}

fn origin<'tcx>(
    body: &Body<'_, 'tcx>,
    argument: &'tcx Expr<'tcx>,
) -> Option<(Span, String)> {
    let value = body.initialized(body.initialized(argument).peel_borrows());
    if !body.ty(value).is_integral() {
        return None;
    }
    let tcx = body.analysis.tcx;
    if matches!(value.kind, ExprKind::Match(..)) {
        return encoding(tcx, body.checked, value);
    }
    let helper = body.call(value)?.def.as_local()?;
    let (checked, expr) = parameter_match(tcx, helper)?;
    encoding(tcx, checked, expr)
}

pub(crate) fn observation<'tcx>(
    body: &mut Body<'_, 'tcx>,
    value: &'tcx Expr<'tcx>,
    key: Symbol,
    field: &str,
) {
    let Some((span, kind)) = origin(body, value) else {
        return;
    };
    let source = location(body.analysis.tcx, span);
    body.record(value.span, "numeric-choice", format!(
        "`{key}` in `{field}` stores the ordinals for {kind} from {source}. Store and encode the named value directly"
    ));
}
