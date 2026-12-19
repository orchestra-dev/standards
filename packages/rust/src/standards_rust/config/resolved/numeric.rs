use std::{collections::BTreeMap, fs, io, path::Path};

use rustc_ast::LitKind;
use rustc_hir::{Expr, ExprKind, HirId, PatKind, StmtKind, def::{DefKind, Res}};
use rustc_middle::ty::{self, TyCtxt, TypeckResults};
use rustc_span::{Span, Symbol, def_id::{DefId, LOCAL_CRATE}, sym};

use crate::analysis::{Body, Call};

fn conversion(tcx: TyCtxt<'_>, def: DefId) -> bool {
    tcx.trait_of_assoc(def).is_some_and(|id| {
        tcx.is_diagnostic_item(sym::From, id) || tcx.is_diagnostic_item(sym::Into, id)
    })
}

fn converted<'tcx>(body: &Body<'_, 'tcx>, expr: &'tcx Expr<'tcx>) -> Option<&'tcx Expr<'tcx>> {
    if let ExprKind::Cast(source, _) = expr.kind {
        return Some(source);
    }
    let call = body.call(expr)?;
    call.first().filter(|_| conversion(body.analysis.tcx, call.def))
}

fn small_literal<'tcx>(body: &Body<'_, 'tcx>, expr: &'tcx Expr<'tcx>) -> Option<u128> {
    let expr = body.initialized(expr);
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

fn choice<'tcx>(body: &Body<'_, 'tcx>, expr: &'tcx Expr<'tcx>) -> bool {
    let expr = body.initialized(expr);
    if !body.ty(expr).is_integral() {
        return false;
    }
    match expr.kind {
        ExprKind::If(_, yes, Some(no)) => two_cases(body, yes, no),
        ExprKind::Match(_, arms, _) => {
            let choices = arms.iter().map(|arm| small_literal(body, arm.body));
            choices.clone().all(|value| matches!(value, Some(0 | 1)))
                && choices.clone().any(|value| value == Some(0))
                && choices.clone().any(|value| value == Some(1))
        }
        _ => converted(body, expr)
            .is_some_and(|source| body.ty(source).is_bool() || choice(body, source)),
    }
}

fn write<'tcx>(body: &mut Body<'_, 'tcx>, value: &'tcx Expr<'tcx>, name: &str, span: Span) {
    if choice(body, value) {
        body.record(span, "numeric-choice", format!(
            "`{name}` stores a two-way choice as 0 or 1. Store an enum that names the two readings and encode that case when writing it out",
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
    match receiver.kind() {
        ty::Int(_) | ty::Uint(_) => {
            tcx.get_diagnostic_item(sym::Result)
                .is_some_and(|result| result.krate == def.krate)
                && matches!(name.as_str(), "to_ne_bytes" | "to_le_bytes" | "to_be_bytes")
        }
        ty::Slice(_) => {
            tcx.get_diagnostic_item(sym::Vec)
                .is_some_and(|vector| vector.krate == def.krate)
                && name.as_str() == "to_vec"
        }
        _ => false,
    }
}

fn forwarded<'tcx>(
    tcx: TyCtxt<'tcx>,
    checked: &TypeckResults<'tcx>,
    expr: &'tcx Expr<'tcx>,
) -> Option<HirId> {
    let expr = expr.peel_blocks().peel_drop_temps();
    match expr.kind {
        ExprKind::Path(ref path) => {
            let Res::Local(local) = checked.qpath_res(path, expr.hir_id) else {
                return None;
            };
            Some(local)
        }
        _ => {
            let call = Call::resolved(checked, expr)?;
            if bytes_operation(tcx, call.def)
                || (checked.expr_ty(expr).is_integral() && conversion(tcx, call.def))
            {
                return forwarded(tcx, checked, call.first()?);
            }
            None
        }
    }
}

fn destination<'tcx>(
    tcx: TyCtxt<'tcx>,
    checked: &TypeckResults<'tcx>,
    value: &'tcx Expr<'tcx>,
) -> Option<&'tcx Expr<'tcx>> {
    let value = value.peel_blocks();
    if matches!(value.kind, ExprKind::Struct(..)) {
        return Some(value);
    }
    let statement = match value.kind {
        ExprKind::Block(block, _) if block.expr.is_none()
            && let [statement] = block.stmts
            && let StmtKind::Semi(expr) | StmtKind::Expr(expr) = statement.kind => expr,
        _ => value,
    };
    let call = Call::resolved(checked, statement.peel_drop_temps())?;
    if call.inherent(tcx, sym::Vec, Symbol::intern("push")) {
        return call.args.last();
    }
    None
}

pub type Destinations = BTreeMap<String, Vec<(usize, String)>>;

fn destination_fields(tcx: TyCtxt<'_>) -> Destinations {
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
        for (index, parameter) in callee.params.iter().enumerate() {
            let PatKind::Binding(mode, binding, _, None) = parameter.pat.kind else {
                continue;
            };
            if !mode.1.is_mut() && let Some(field) = fields
                .iter()
                .find(|field| forwarded(tcx, checked, field.expr) == Some(binding))
            {
                destinations
                    .entry(tcx.def_path_hash(owner.to_def_id()).0.to_hex())
                    .or_default()
                    .push((index, field.ident.name.to_string()));
            }
        }
    }
    destinations
}

pub fn exported(tcx: TyCtxt<'_>, directory: &Path) -> io::Result<Destinations> {
    let destinations = destination_fields(tcx);
    if !destinations.is_empty() {
        let id = tcx.stable_crate_id(LOCAL_CRATE).as_u64();
        let path = directory.join(format!("{id}.destinations"));
        fs::write(path, serde_json::to_vec(&destinations)?)?;
    }
    Ok(destinations)
}

pub fn imported(
    tcx: TyCtxt<'_>,
    directory: &Path,
    mut destinations: Destinations,
) -> io::Result<Destinations> {
    for &dependency in tcx.crates(()) {
        let id = tcx.stable_crate_id(dependency).as_u64();
        let path = directory.join(format!("{id}.destinations"));
        if path.try_exists()? {
            let fields: Destinations = serde_json::from_slice(&fs::read(path)?)?;
            destinations.extend(fields);
        }
    }
    Ok(destinations)
}

pub fn operation<'tcx>(body: &mut Body<'_, 'tcx>, call: &Call<'tcx>) {
    let tcx = body.analysis.tcx;
    let id = tcx.def_path_hash(call.def).0.to_hex();
    let Some(fields) = body.analysis.destinations.get(&id) else {
        return;
    };
    let arguments = call.receiver.into_iter().chain(call.args);
    for (index, name) in fields.clone() {
        if let Some(argument) = arguments.clone().nth(index) {
            let destination = match call.args {
                [.., label, value] if value.hir_id == argument.hir_id
                    && let Some(key) = field_label(body, label) => format!("{key}` in `{name}"),
                _ => name,
            };
            write(body, argument, &destination, argument.span);
        }
    }
}

fn field_label<'tcx>(body: &Body<'_, 'tcx>, label: &'tcx Expr<'tcx>) -> Option<Symbol> {
    let mut label = body.initialized(label);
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

pub fn expression<'tcx>(body: &mut Body<'_, 'tcx>, expr: &'tcx Expr<'tcx>) {
    match expr.kind {
        ExprKind::Struct(_, fields, _) => {
            for field in fields {
                write(body, field.expr, field.ident.name.as_str(), field.ident.span);
            }
        }
        ExprKind::Assign(target, value, _) => {
            if let ExprKind::Field(_, field) = target.kind {
                write(body, value, field.name.as_str(), field.span);
            }
        }
        _ => {}
    }
}
