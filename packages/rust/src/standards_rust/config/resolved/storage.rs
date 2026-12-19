use rustc_hir::{Expr, ExprKind, LetStmt, Node, PatKind, def::DefKind};
use rustc_middle::ty::{self, Ty};
use rustc_span::{Span, Symbol, sym};

use crate::analysis::{Analysis, Body};

pub fn carries(value: Ty<'_>) -> bool {
    match value.kind() {
        ty::Bool => true,
        ty::Array(element, _) | ty::Slice(element) | ty::Ref(_, element, _) => carries(*element),
        ty::Tuple(fields) => fields.iter().any(carries),
        ty::Adt(def, args) if !def.is_phantom_data() => args.types().any(carries),
        _ => false,
    }
}

fn replacement(value: Ty<'_>, purpose: &str) -> String {
    format!(
        "{purpose} stores `{value}` with Boolean data. Store the keys for membership or represent the states with a named enum"
    )
}

pub fn declarations(analysis: &mut Analysis<'_>) {
    let tcx = analysis.tcx;
    for id in tcx.iter_local_def_id() {
        let purpose = match tcx.def_kind(id) {
            DefKind::Field => "this field",
            DefKind::TyAlias => "this alias",
            DefKind::Static { .. } => "this static",
            DefKind::Fn | DefKind::AssocFn => {
                let signature = tcx.fn_sig(id).instantiate_identity().skip_binder();
                if analysis.inventory {
                    for input in signature.inputs().iter().filter(|input| carries(**input)) {
                        analysis.record(
                            id,
                            tcx.def_span(id),
                            "inventory-boolean-parameter",
                            format!("{input}"),
                        );
                    }
                }
                let value = signature.output();
                if !value.is_bool() && carries(value) {
                    analysis.record(
                        id,
                        tcx.def_span(id),
                        "bool-storage",
                        replacement(value, "this return type"),
                    );
                }
                continue;
            }
            _ => continue,
        };
        let value = tcx.type_of(id).instantiate_identity().skip_norm_wip();
        if carries(value) {
            analysis.record(
                id,
                tcx.def_span(id),
                "bool-storage",
                replacement(value, purpose),
            );
        }
    }
}

fn empty_collection<'tcx>(body: &Body<'_, 'tcx>, local: &LetStmt<'tcx>) -> bool {
    local.init.is_some_and(|initializer| {
        body.call(initializer).is_some_and(|call| {
            call.receiver.is_none()
                && call.args.is_empty()
                && [
                    sym::BTreeMap,
                    sym::HashMap,
                    sym::Vec,
                    Symbol::intern("BTreeSet"),
                    sym::HashSet,
                ]
                .into_iter()
                .any(|family| call.inherent(body.analysis.tcx, family, sym::new))
        })
    })
}

pub fn binding<'tcx>(body: &mut Body<'_, 'tcx>, local: &'tcx LetStmt<'tcx>) {
    let Some(value) = body.checked.node_type_opt(local.pat.hir_id) else {
        return;
    };
    let PatKind::Binding(mode, ..) = local.pat.kind else {
        return;
    };
    if !carries(value) || empty_collection(body, local) {
        return;
    }
    if value.is_bool() && !mode.1.is_mut() {
        return;
    }
    let purpose = if value.is_bool() {
        "this mutable binding"
    } else {
        "this binding"
    };
    body.record(local.pat.span, "bool-storage", replacement(value, purpose));
}

fn immediate(body: &Body<'_, '_>, expr: &Expr<'_>) -> bool {
    for (_, parent) in body.analysis.tcx.hir_parent_iter(expr.hir_id) {
        match parent {
            Node::Expr(parent)
                if matches!(parent.kind, ExprKind::Block(..) | ExprKind::DropTemps(_)) => {}
            Node::Block(_) => {}
            Node::Expr(parent) => return matches!(parent.kind, ExprKind::Match(..)),
            Node::LetStmt(local) => {
                return matches!(local.pat.kind, PatKind::Binding(..) | PatKind::Tuple(..));
            }
            _ => return false,
        }
    }
    false
}

fn stored(body: &mut Body<'_, '_>, expr: &Expr<'_>, span: Span, purpose: &str) {
    let value = body.ty(expr);
    if carries(value) {
        body.record(span, "bool-storage", replacement(value, purpose));
    }
}

fn closure(body: &mut Body<'_, '_>, expr: &Expr<'_>) {
    let ty::Closure(_, args) = body.ty(expr).kind() else {
        return;
    };
    let signature = args.as_closure().sig().skip_binder();
    let input = signature
        .inputs()
        .iter()
        .find(|value| carries(**value))
        .map(|value| (*value, "this closure input"));
    let output = signature.output();
    let output = (!output.is_bool() && carries(output)).then_some((output, "this closure output"));
    let capture = args
        .as_closure()
        .upvar_tys()
        .iter()
        .find(|value| carries(*value))
        .map(|value| (value, "this closure capture"));
    if let Some((value, purpose)) = input.or(output).or(capture) {
        body.record(expr.span, "bool-storage", replacement(value, purpose));
    }
}

fn collection_write<'tcx>(body: &mut Body<'_, 'tcx>, expr: &'tcx Expr<'tcx>) {
    let Some(call) = body.call(expr) else { return };
    let Some(receiver) = call.first() else { return };
    let insert = Symbol::intern("insert");
    let pushes = [
        (sym::BTreeMap, insert),
        (sym::HashMap, insert),
        (sym::Vec, Symbol::intern("push")),
    ];
    if pushes
        .into_iter()
        .any(|(family, name)| call.inherent(body.analysis.tcx, family, name))
    {
        stored(body, receiver, expr.span, "this collection write");
    }
}

pub fn expression<'tcx>(body: &mut Body<'_, 'tcx>, expr: &'tcx Expr<'tcx>) {
    match expr.kind {
        ExprKind::Array(_) | ExprKind::Repeat(..)
            if !expr.span.from_expansion() && !immediate(body, expr) =>
        {
            stored(body, expr, expr.span, "this array");
        }
        ExprKind::Struct(..) | ExprKind::Tup(_) if !immediate(body, expr) => {
            let escaping = body.analysis.tcx.hir_parent_iter(expr.hir_id).next()
                .is_some_and(|(_, parent)| !matches!(parent, Node::Expr(parent) if matches!(parent.kind, ExprKind::Call(..) | ExprKind::MethodCall(..))));
            if escaping {
                stored(body, expr, expr.span, "this aggregate");
            }
        }
        ExprKind::Assign(destination, value, _)
            if matches!(destination.kind, ExprKind::Field(..) | ExprKind::Index(..)) =>
        {
            stored(body, value, expr.span, "this write")
        }
        ExprKind::Closure(_) => closure(body, expr),
        _ => {}
    }
    collection_write(body, expr);
}
