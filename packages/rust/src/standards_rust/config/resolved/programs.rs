use std::collections::HashMap;

use rustc_hir::{Expr, ExprKind};
use rustc_middle::ty::{self, Ty};
use rustc_span::{Symbol, def_id::DefId, sym};

use crate::analysis::Body;
use crate::enums::{grouped, variant};

struct Builder<'tcx> {
    function: DefId,
    output: Ty<'tcx>,
    instruction: Symbol,
}

fn builder<'tcx>(
    body: &Body<'_, 'tcx>,
    value: &'tcx Expr<'tcx>,
) -> Option<Builder<'tcx>> {
    let tcx = body.analysis.tcx;
    let call = body.call(grouped(value))?;
    let last = grouped(call.args.last()?);
    let ty::Adt(steps, _) = *body.ty(last).kind() else {
        return None;
    };
    let output = body.ty(value);
    let ty::Adt(program, args) = *output.kind() else {
        return None;
    };
    if !steps.is_enum() || !program.is_struct() {
        return None;
    }
    let [field] = program.non_enum_variant().fields.raw.as_slice() else {
        return None;
    };
    let storage = field.ty(tcx, args).skip_norm_wip();
    let ty::Adt(vector, elements) = storage.kind() else {
        return None;
    };
    if !tcx.is_diagnostic_item(sym::Vec, vector.did())
        || elements.type_at(0) != body.ty(last)
    {
        return None;
    }
    let constructor = if let ExprKind::Call(callee, _) = last.kind {
        callee
    } else {
        last
    };
    let path = if let ExprKind::Path(ref reference) = constructor.kind {
        reference
    } else if let ExprKind::Struct(reference, ..) = constructor.kind {
        reference
    } else {
        return None;
    };
    let resolved = body.checked.qpath_res(path, constructor.hir_id);
    Some(Builder {
        function: call.def,
        output,
        instruction: variant(tcx, steps, resolved)?,
    })
}

pub(crate) fn roles<'tcx>(body: &mut Body<'_, 'tcx>, expr: &'tcx Expr<'tcx>) {
    let ExprKind::Struct(_, fields, _) = expr.kind else {
        return;
    };
    let mut endings = HashMap::new();
    for field in fields {
        let Some(built) = builder(body, field.expr) else {
            continue;
        };
        let name = field.ident.name;
        let step = built.instruction;
        let (first, prior) = *endings
            .entry((built.function, built.output))
            .or_insert((name, step));
        if prior != step {
            body.record(expr.span, "model-program-roles", format!("The same builder receives `{prior}` for `{first}` and `{step}` for `{name}`. Check whether these programs need different endings. Validate each role at construction and decode, including empty programs and jump targets"));
            return;
        }
    }
}
