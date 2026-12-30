use std::collections::HashMap;

use rustc_hir::{
    Expr, ExprKind,
    def::{DefKind, Res},
};
use rustc_middle::ty::{
    self,
    adjustment::{Adjust, DerefAdjustKind},
};
use rustc_span::{Symbol, def_id::DefId, sym};

use serde::Serialize;

use crate::analysis::{Analysis, Body, Call};
use crate::proof::{Declaration, SourceProof};

pub(crate) fn inspect<'tcx>(
    body: &mut Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
    call: &Call<'tcx>,
) {
    if let ExprKind::MethodCall(method, ..) = expr.kind
        && method.ident.name.as_str() == "unwrap_or"
    {
        let field = copied_field(body, expr, call);
        body.analysis
            .prove((body.owner, expr.span), "previous-field", field);
    }
}

#[derive(Serialize)]
enum Shape {
    Primitive(String),
    Repeated(usize),
    Local {
        declaration: Declaration,
        arguments: Vec<Self>,
        variants: Vec<Variant>,
    },
}

#[derive(Serialize)]
struct Variant {
    declaration: Declaration,
    fields: Vec<Field>,
}

#[derive(Serialize)]
struct Field {
    declaration: Declaration,
    value: Shape,
}

#[derive(Serialize)]
struct Initializer {
    record: Declaration,
    arguments: Vec<Shape>,
    field: Field,
}

fn declaration(analysis: &Analysis<'_>, id: DefId) -> Option<Declaration> {
    if !id.is_local() {
        return None;
    }
    Declaration::of(analysis, id)
}

fn arguments<'tcx>(
    analysis: &Analysis<'tcx>,
    args: ty::GenericArgs<'tcx>,
    seen: &mut HashMap<ty::Ty<'tcx>, usize>,
) -> Option<Vec<Shape>> {
    args.iter()
        .map(|arg| shape(analysis, arg.as_type()?, seen))
        .collect()
}

fn shape<'tcx>(
    analysis: &Analysis<'tcx>,
    ty: ty::Ty<'tcx>,
    seen: &mut HashMap<ty::Ty<'tcx>, usize>,
) -> Option<Shape> {
    if matches!(
        ty.kind(),
        ty::Bool | ty::Char | ty::Uint(_) | ty::Int(_) | ty::Float(_)
    ) {
        return Some(Shape::Primitive(ty.to_string()));
    }
    let ty::Adt(def, args) = *ty.kind() else {
        return None;
    };
    if def.is_union() {
        return None;
    }
    if let Some(&index) = seen.get(&ty) {
        return Some(Shape::Repeated(index));
    }
    let _ = seen.insert(ty, seen.len());
    let item = declaration(analysis, def.did())?;
    let arguments = arguments(analysis, args, seen)?;
    let mut variants = Vec::new();
    for variant in def.variants() {
        let mut fields = Vec::new();
        for field in &variant.fields {
            let value = field.ty(analysis.tcx, args).skip_norm_wip();
            fields.push(Field {
                declaration: declaration(analysis, field.did)?,
                value: shape(analysis, value, seen)?,
            });
        }
        variants.push(Variant {
            declaration: declaration(analysis, variant.def_id)?,
            fields,
        });
    }
    Some(Shape::Local {
        declaration: item,
        arguments,
        variants,
    })
}

fn copied_field<'tcx>(
    body: &Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
    call: &Call<'tcx>,
) -> Option<SourceProof> {
    let tcx = body.analysis.tcx;
    let (Some(receiver), [fallback]) = (call.receiver, call.args) else {
        return None;
    };
    let name = Symbol::intern("unwrap_or");
    if !(call.inherent(tcx, sym::Option, name)
        || call.inherent(tcx, sym::Result, name))
        || body.analysis.has_macro(expr.span)
        || receiver.span.from_expansion()
    {
        return None;
    }
    let field = fallback.peel_borrows();
    let ExprKind::Field(base, _) = field.kind else {
        return None;
    };
    let mut place = fallback;
    loop {
        if place.span.from_expansion()
            || body.checked.expr_adjustments(place).iter().any(|step| {
                matches!(
                    step.kind,
                    Adjust::Deref(DerefAdjustKind::Overloaded(_))
                ) && !matches!(body.ty(place).peel_refs().kind(), ty::Adt(def, _) if tcx.is_diagnostic_item(sym::Vec, def.did()) || tcx.is_diagnostic_item(sym::String, def.did()))
            })
        {
            return None;
        }
        if let ExprKind::Field(inner, _) | ExprKind::AddrOf(_, _, inner) =
            place.kind
        {
            place = inner;
            continue;
        }
        if let ExprKind::Path(ref path) = place.kind
            && matches!(
                body.checked.qpath_res(path, place.hir_id),
                Res::Local(_)
                    | Res::Def(DefKind::Const | DefKind::AssocConst, _)
            )
        {
            break;
        }
        return None;
    }
    destination(body, expr, field, base)
}

fn destination<'tcx>(
    body: &Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
    fallback: &'tcx Expr<'tcx>,
    base: &'tcx Expr<'tcx>,
) -> Option<SourceProof> {
    let tcx = body.analysis.tcx;
    let record = body.ty(base).peel_refs();
    let label = || {
        SourceProof::new(
            tcx,
            expr.span,
            &(record.to_string(), body.ty(fallback).to_string()),
        )
    };
    let ty::Adt(def, args) = *record.kind() else {
        return label();
    };
    if !def.is_struct() || !def.did().is_local() {
        return label();
    }
    let read = &def.non_enum_variant().fields
        [body.checked.opt_field_index(fallback.hir_id)?];
    let mut seen = HashMap::new();
    let identity = Initializer {
        record: declaration(body.analysis, def.did())?,
        arguments: match arguments(body.analysis, args, &mut seen) {
            Some(types) => types,
            None => vec![Shape::Primitive(record.to_string())],
        },
        field: Field {
            declaration: declaration(body.analysis, read.did)?,
            value: match shape(body.analysis, body.ty(fallback), &mut seen) {
                Some(ty) => ty,
                None => Shape::Primitive(body.ty(fallback).to_string()),
            },
        },
    };
    SourceProof::new(tcx, expr.span, &identity)
}
