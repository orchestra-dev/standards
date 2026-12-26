use std::collections::HashMap;

use rustc_hir::{BindingMode, Expr, ExprKind, Node, PatKind, def::Res};
use rustc_middle::ty::{self, TypeVisitableExt, print::with_no_trimmed_paths};
use rustc_span::{
    SourceFileHash, SourceFileHashAlgorithm, Span, Symbol,
    def_id::{DefId, LOCAL_CRATE},
    sym,
};

use serde::Serialize;

use crate::analysis::{Analysis, Body, Call, Site};

pub(crate) fn inspect<'tcx>(
    body: &mut Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
    call: &Call<'tcx>,
) {
    if let ExprKind::MethodCall(method, ..) = expr.kind
        && method.ident.name.as_str() == "unwrap_or"
    {
        let field = copied_field(body, expr, call);
        body.analysis.previous_field((body.owner, expr.span), field);
    }
}

#[derive(Serialize)]
pub(crate) struct PreviousField {
    source_sha256: String,
    identity_sha256: String,
}

#[derive(Serialize)]
struct Declaration {
    name: String,
    origin: Site,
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
    let tcx = analysis.tcx;
    let span = tcx.def_span(id);
    if span.from_expansion() {
        return None;
    }
    Some(Declaration {
        name: with_no_trimmed_paths!(tcx.def_path_str(id)),
        origin: analysis.site(span)?,
    })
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
) -> Option<PreviousField> {
    let tcx = body.analysis.tcx;
    let (Some(receiver), [fallback]) = (call.receiver, call.args) else {
        return None;
    };
    let ExprKind::Field(base, _) = fallback.kind else {
        return None;
    };
    let ExprKind::Path(path) = &base.kind else {
        return None;
    };
    let Res::Local(binding) = body.checked.qpath_res(path, base.hir_id) else {
        return None;
    };
    let Node::Pat(pattern) = tcx.hir_node(binding) else {
        return None;
    };
    if !matches!(
        pattern.kind,
        PatKind::Binding(BindingMode::NONE, _, _, None)
    ) || pattern.span.from_expansion()
        || !call.inherent(tcx, sym::Option, Symbol::intern("unwrap_or"))
        || [expr, receiver, fallback, base].iter().any(|part| {
            part.span.from_expansion()
                || !body.checked.expr_adjustments(part).is_empty()
        })
    {
        return None;
    }
    destination(body, expr, fallback, base)
}

fn destination<'tcx>(
    body: &Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
    fallback: &'tcx Expr<'tcx>,
    base: &'tcx Expr<'tcx>,
) -> Option<PreviousField> {
    let tcx = body.analysis.tcx;
    let mut parents = tcx.hir_parent_iter(expr.hir_id);
    let (_, Node::ExprField(field)) = parents.next()? else {
        return None;
    };
    let (_, Node::Expr(record)) = parents.next()? else {
        return None;
    };
    let record_ty = body.ty(record);
    let ty::Adt(def, args) = *record_ty.kind() else {
        return None;
    };
    if !def.is_struct()
        || def.non_enum_variant().ctor.is_some()
        || record_ty != body.ty(base)
        || record_ty.has_param()
        || record_ty.has_aliases()
        || !matches!(record.kind, ExprKind::Struct(..))
        || record.span.from_expansion()
        || field.span.from_expansion()
        || field.expr.hir_id != expr.hir_id
        || !tcx.type_is_copy_modulo_regions(
            ty::TypingEnv::non_body_analysis(tcx, body.owner),
            body.ty(fallback),
        )
    {
        return None;
    }
    let fields = &def.non_enum_variant().fields;
    let read = &fields[body.checked.opt_field_index(fallback.hir_id)?];
    let written = &fields[body.checked.opt_field_index(field.hir_id)?];
    if read.did != written.did || body.analysis.has_macro(expr.span) {
        return None;
    }
    let mut seen = HashMap::new();
    let identity = Initializer {
        record: declaration(body.analysis, def.did())?,
        arguments: arguments(body.analysis, args, &mut seen)?,
        field: Field {
            declaration: declaration(body.analysis, written.did)?,
            value: shape(body.analysis, body.ty(fallback), &mut seen)?,
        },
    };
    Some(PreviousField {
        source_sha256: source_hash(tcx, expr.span)?,
        identity_sha256: digest(&serde_json::to_vec(&identity).ok()?)?,
    })
}

fn source_hash(tcx: ty::TyCtxt<'_>, span: Span) -> Option<String> {
    let file = tcx.sess.source_map().lookup_source_file(span.lo());
    if file.cnum != LOCAL_CRATE || !file.normalized_pos.is_empty() {
        return None;
    }
    digest(file.src.as_ref()?.as_bytes())
}

fn digest(bytes: &[u8]) -> Option<String> {
    let hash =
        SourceFileHash::new_in_memory(SourceFileHashAlgorithm::Sha256, bytes);
    Some(hash.to_string().strip_prefix("sha256=")?.to_owned())
}
