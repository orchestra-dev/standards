use std::{collections::BTreeMap, fs, io, path::Path};

use rustc_ast::LitKind;
use rustc_hir::{
    Expr, ExprKind, HirId, PatKind, StmtKind,
    def::{DefKind, Res},
};
use rustc_middle::ty::{self, TyCtxt, TypeckResults};
use rustc_span::{
    Span, Symbol,
    def_id::{DefId, LOCAL_CRATE},
    sym,
};

use crate::analysis::{Body, Call};
use crate::serialized::{self, Encoders, Flow};

fn conversion(tcx: TyCtxt<'_>, def: DefId) -> bool {
    matches!(tcx.trait_of_assoc(def), Some(id)
        if tcx.is_diagnostic_item(sym::From, id) || tcx.is_diagnostic_item(sym::Into, id))
}

fn converted<'tcx>(
    body: &Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
) -> Option<&'tcx Expr<'tcx>> {
    if let ExprKind::Cast(source, _) = expr.kind {
        return Some(source);
    }
    let call = body.call(expr)?;
    call.first()
        .filter(|_| conversion(body.analysis.tcx, call.def))
}

fn small_literal<'tcx>(
    body: &Body<'_, 'tcx>,
    operand: &'tcx Expr<'tcx>,
) -> Option<u128> {
    let expr = body.initialized(operand);
    if let ExprKind::Lit(literal) = expr.kind
        && let LitKind::Int(value, _) = literal.node
    {
        return Some(value.get());
    }
    let source = converted(body, expr)?;
    if body.ty(source).is_integral() && body.ty(expr).is_integral() {
        return small_literal(body, source);
    }
    None
}

fn two_cases<'tcx>(
    body: &Body<'_, 'tcx>,
    first: &'tcx Expr<'tcx>,
    second: &'tcx Expr<'tcx>,
) -> bool {
    matches!(
        (small_literal(body, first), small_literal(body, second)),
        (Some(0), Some(1)) | (Some(1), Some(0)),
    )
}

fn choice<'tcx>(
    body: &Body<'_, 'tcx>,
    operand: &'tcx Expr<'tcx>,
) -> Option<Span> {
    let expr = body.initialized(operand);
    if let ExprKind::AddrOf(_, _, borrowed) = expr.kind {
        return choice(body, borrowed);
    }
    if !body.ty(expr).is_integral() {
        return None;
    }
    if let ExprKind::If(_, yes, Some(no)) = expr.kind {
        return if two_cases(body, yes, no) {
            Some(expr.span)
        } else {
            None
        };
    }
    if let ExprKind::Match(_, arms, _) = expr.kind {
        let choices = arms.iter().map(|arm| small_literal(body, arm.body));
        let binary = choices.clone().all(|value| matches!(value, Some(0 | 1)))
            && choices.clone().any(|value| value == Some(0))
            && choices.clone().any(|value| value == Some(1));
        return if binary { Some(expr.span) } else { None };
    }
    let source = converted(body, expr)?;
    if body.ty(source).is_bool() {
        return Some(expr.span);
    }
    choice(body, source)
}

fn write<'tcx>(
    body: &mut Body<'_, 'tcx>,
    value: &'tcx Expr<'tcx>,
    name: &str,
    span: Span,
) {
    if let Some(source) = choice(body, value)
        && let Some(origin) = body.analysis.site(source)
    {
        body.record(span, "numeric-choice", format!(
            "`{name}` stores the two-way choice from line {}, column {} as 0 or 1. Store an enum that names the two readings and encode that case when writing it out", origin.line, origin.column,
        ));
    }
}

fn bytes_operation(tcx: TyCtxt<'_>, def: DefId) -> bool {
    let Some(implementation) = tcx.impl_of_assoc(def) else {
        return false;
    };
    if tcx.impl_opt_trait_ref(implementation).is_some() {
        return false;
    }
    let receiver = tcx
        .type_of(implementation)
        .instantiate_identity()
        .skip_norm_wip();
    let name = tcx.item_name(def);
    if matches!(receiver.kind(), ty::Int(_) | ty::Uint(_)) {
        return matches!(tcx.get_diagnostic_item(sym::Result), Some(result) if result.krate == def.krate)
            && matches!(
                name.as_str(),
                "to_ne_bytes" | "to_le_bytes" | "to_be_bytes"
            );
    }
    matches!(receiver.kind(), ty::Slice(_))
        && matches!(tcx.get_diagnostic_item(sym::Vec), Some(vector) if vector.krate == def.krate)
        && name.as_str() == "to_vec"
}

fn forwarded<'tcx>(
    tcx: TyCtxt<'tcx>,
    checked: &TypeckResults<'tcx>,
    operand: &'tcx Expr<'tcx>,
) -> Option<HirId> {
    let expr = operand.peel_blocks().peel_drop_temps();
    if let ExprKind::Path(ref path) = expr.kind {
        let Res::Local(local) = checked.qpath_res(path, expr.hir_id) else {
            return None;
        };
        return Some(local);
    }
    let call = Call::resolved(checked, expr)?;
    if bytes_operation(tcx, call.def)
        || (checked.expr_ty(expr).is_integral() && conversion(tcx, call.def))
    {
        return forwarded(tcx, checked, call.first()?);
    }
    None
}

fn destination<'tcx>(
    tcx: TyCtxt<'tcx>,
    checked: &TypeckResults<'tcx>,
    operand: &'tcx Expr<'tcx>,
) -> Option<&'tcx Expr<'tcx>> {
    let value = serialized::success(tcx, checked, operand);
    if matches!(value.kind, ExprKind::Struct(..)) {
        return Some(value);
    }
    let statement = if let ExprKind::Block(block, _) = value.kind
        && block.expr.is_none()
        && let [statement] = block.stmts
        && let StmtKind::Semi(expr) | StmtKind::Expr(expr) = statement.kind
    {
        expr
    } else {
        value
    };
    let call = Call::resolved(checked, statement.peel_drop_temps())?;
    if call.inherent(tcx, sym::Vec, Symbol::intern("push")) {
        return call.args.last();
    }
    None
}

pub(crate) type Destinations = BTreeMap<String, Vec<(usize, String)>>;

fn destination_fields(tcx: TyCtxt<'_>, encoders: &Encoders) -> Destinations {
    let mut destinations = Destinations::new();
    for owner in tcx.hir_body_owners() {
        if !matches!(tcx.def_kind(owner), DefKind::Fn | DefKind::AssocFn)
            || !tcx.has_typeck_results(owner)
        {
            continue;
        }
        let callee = tcx.hir_body_owned_by(owner);
        let checked = tcx.typeck_body(callee.id());
        let Some(record) = destination(tcx, checked, callee.value) else {
            continue;
        };
        let ExprKind::Struct(_, fields, _) = record.peel_blocks().kind else {
            continue;
        };
        let flow = Flow::new(tcx, callee, encoders);
        let writes = forwarded_fields(tcx, &flow, callee, fields);
        if !writes.is_empty() {
            let _ = destinations.insert(
                tcx.def_path_hash(owner.to_def_id()).0.to_hex(),
                writes,
            );
        }
    }
    destinations
}

fn forwarded_fields<'tcx>(
    tcx: TyCtxt<'tcx>,
    flow: &Flow<'_, 'tcx>,
    callee: &'tcx rustc_hir::Body<'tcx>,
    fields: &'tcx [rustc_hir::ExprField<'tcx>],
) -> Vec<(usize, String)> {
    let checked = tcx.typeck_body(callee.id());
    callee
        .params
        .iter()
        .enumerate()
        .filter_map(|(index, parameter)| {
            let PatKind::Binding(mode, binding, _, None) = parameter.pat.kind
            else {
                return None;
            };
            if mode.1.is_mut() {
                return None;
            }
            let field = fields.iter().find(|field| {
                forwarded(tcx, checked, field.expr) == Some(binding)
                    || flow.encoded(field.expr) == Some(binding)
            })?;
            Some((index, field.ident.name.to_string()))
        })
        .collect()
}

#[derive(serde::Serialize, serde::Deserialize, Default)]
struct Exports {
    encoders: Encoders,
    fields: Destinations,
}

pub(crate) fn destinations(
    tcx: TyCtxt<'_>,
    directory: &Path,
) -> io::Result<Destinations> {
    let mut known = Exports::default();
    for &dependency in tcx.crates(()) {
        let id = tcx.stable_crate_id(dependency).as_u64();
        let path = directory.join(format!("{id}.destinations"));
        if path.try_exists()? {
            let exports: Exports = serde_json::from_slice(&fs::read(path)?)?;
            known.encoders.extend(exports.encoders);
            known.fields.extend(exports.fields);
        }
    }
    let encoders = serialized::encoders(tcx, &mut known.encoders);
    let fields = destination_fields(tcx, &known.encoders);
    let exports = Exports { encoders, fields };
    if !exports.fields.is_empty() || !exports.encoders.is_empty() {
        let id = tcx.stable_crate_id(LOCAL_CRATE).as_u64();
        let path = directory.join(format!("{id}.destinations"));
        fs::write(path, serde_json::to_vec(&exports)?)?;
    }
    known.fields.extend(exports.fields);
    Ok(known.fields)
}

pub(crate) fn operation<'tcx>(body: &mut Body<'_, 'tcx>, call: &Call<'tcx>) {
    let tcx = body.analysis.tcx;
    let id = tcx.def_path_hash(call.def).0.to_hex();
    let Some(fields) = body.analysis.destinations.get(&id) else {
        return;
    };
    let arguments = call.receiver.into_iter().chain(call.args);
    for (index, name) in fields.clone() {
        let Some(argument) = arguments.clone().nth(index) else {
            continue;
        };
        let destination = if let [.., label, value] = call.args
            && value.hir_id == argument.hir_id
            && let Some(key) = field_label(body, label)
        {
            crate::ordinals::observation(body, argument, key, &name);
            format!("{key}` in `{name}")
        } else {
            name
        };
        write(body, argument, &destination, argument.span);
    }
}

fn field_label<'tcx>(
    body: &Body<'_, 'tcx>,
    operand: &'tcx Expr<'tcx>,
) -> Option<Symbol> {
    let mut label = body.initialized(operand);
    if let ty::Adt(owner, _) = body.ty(label).kind()
        && body.analysis.tcx.lang_items().string() == Some(owner.did())
    {
        label = body.initialized(converted(body, label)?);
    }
    if let ExprKind::Lit(literal) = label.kind
        && let LitKind::Str(key, _) = literal.node
    {
        return Some(key);
    }
    None
}

pub(crate) fn expression<'tcx>(
    body: &mut Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
) {
    if let ExprKind::Struct(_, fields, _) = expr.kind {
        for field in fields {
            write(
                body,
                field.expr,
                field.ident.name.as_str(),
                field.ident.span,
            );
        }
    }
    if let ExprKind::Assign(target, value, _) = expr.kind
        && let ExprKind::Field(_, field) = target.kind
    {
        write(body, value, field.name.as_str(), field.span);
    }
}
