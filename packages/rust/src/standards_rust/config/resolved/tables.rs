use std::collections::{HashMap, HashSet};

use rustc_hir::{
    BindingMode, ConstItemRhs, Expr, ExprKind, HirId, ItemKind, LoopSource,
    MatchSource, Pat, PatKind, QPath, StmtKind, TyKind,
    def::{DefKind, Res},
    def_id::{DefId, LocalDefId},
    intravisit::{self, Visitor},
};
use rustc_middle::{
    hir::nested_filter,
    ty::{self, Ty, TyCtxt, TypeckResults},
};
use rustc_span::{Span, Symbol};

use crate::analysis::Analysis;

#[derive(PartialEq, Eq)]
enum Role {
    Function,
    Nominal(DefId),
    Number,
    Boolean,
    Character,
    Text,
}

fn carries_tuple(value: Ty<'_>) -> bool {
    let ty = value.peel_refs();
    if let ty::Array(element, _) | ty::Slice(element) = ty.kind() {
        return carries_tuple(*element);
    }
    matches!(ty.kind(), ty::Tuple(fields) if !fields.is_empty())
}

fn role<'tcx>(tcx: TyCtxt<'tcx>, ty: Ty<'tcx>) -> Option<Role> {
    if let ty::Adt(adt, args) = ty.kind()
        && args.is_empty()
        && (adt.is_enum()
            || (adt.is_struct() && adt.non_enum_variant().fields.len() == 1))
    {
        return Some(Role::Nominal(adt.did()));
    }
    if matches!(ty.kind(), ty::FnPtr(..)) {
        let signature = ty.fn_sig(tcx).skip_binder();
        if signature.inputs_and_output.iter().any(carries_tuple) {
            return None;
        }
        return Some(Role::Function);
    }
    if matches!(ty.kind(), ty::Int(_) | ty::Uint(_) | ty::Float(_)) {
        return Some(Role::Number);
    }
    if ty.is_bool() {
        return Some(Role::Boolean);
    }
    if ty.is_char() {
        return Some(Role::Character);
    }
    if matches!(ty.kind(), ty::Ref(region, inner, rustc_hir::Mutability::Not)
        if region.is_static() && inner.is_str())
    {
        return Some(Role::Text);
    }
    None
}

struct Table {
    name: Symbol,
    declaration: Span,
    rows: Vec<Span>,
}

fn table(tcx: TyCtxt<'_>, id: LocalDefId) -> Option<Table> {
    let item = tcx.hir_node_by_def_id(id).expect_item();
    let ItemKind::Const(
        name,
        generics,
        annotation,
        ConstItemRhs::Body(initializer),
    ) = item.kind
    else {
        return None;
    };
    if item.span.from_expansion()
        || !item.vis_span.is_empty()
        || tcx.visibility(id).is_public()
        || tcx.effective_visibilities(()).is_exported(id)
        || !generics.params.is_empty()
        || !generics.predicates.is_empty()
    {
        return None;
    }
    let row_type = typed_roles(tcx, id, annotation)?;
    let init = tcx.hir_body(initializer).value;
    let ExprKind::Array(elements) = init.kind else {
        return None;
    };
    if elements.is_empty() || init.span.from_expansion() {
        return None;
    }
    let rows = std::iter::once(Some(row_type))
        .chain(elements.iter().map(authored_row))
        .collect::<Option<Vec<_>>>()?;
    Some(Table {
        name: name.name,
        declaration: name.span,
        rows,
    })
}

fn typed_roles(
    tcx: TyCtxt<'_>,
    id: LocalDefId,
    annotation: &rustc_hir::Ty<'_>,
) -> Option<Span> {
    let TyKind::Array(row_type, _) = annotation.kind else {
        return None;
    };
    if !matches!(row_type.kind, TyKind::Tup([_, _])) {
        return None;
    }
    let ty::Array(row, _) = *tcx
        .type_of(id)
        .instantiate_identity()
        .skip_norm_wip()
        .kind()
    else {
        return None;
    };
    let ty::Tuple(columns) = row.kind() else {
        return None;
    };
    let [left, right] = columns.as_slice() else {
        return None;
    };
    let typing =
        ty::TypingEnv::post_analysis_no_rigid_aliases(tcx, id.to_def_id());
    if role(tcx, *left)? == role(tcx, *right)?
        || !left.is_freeze(tcx, typing)
        || !right.is_freeze(tcx, typing)
        || row_type.span.from_expansion()
    {
        return None;
    }
    Some(row_type.span)
}

fn authored_row(row: &Expr<'_>) -> Option<Span> {
    let ExprKind::Tup([left, right]) = row.kind else {
        return None;
    };
    if left.span.from_expansion()
        || right.span.from_expansion()
        || row.span.from_expansion()
    {
        return None;
    }
    Some(row.span)
}

fn binding(
    checked: &TypeckResults<'_>,
    pattern: &Pat<'_>,
) -> Option<(Symbol, HirId)> {
    let PatKind::Binding(BindingMode::NONE, id, name, None) = pattern.kind
    else {
        return None;
    };
    if pattern.span.from_expansion()
        || name.name.as_str().starts_with('_')
        || checked.pat_binding_modes().get(id).copied()
            != Some(BindingMode::NONE)
    {
        return None;
    }
    Some((name.name, id))
}

struct RoleUses<'tcx> {
    checked: &'tcx TypeckResults<'tcx>,
    bindings: Option<HashSet<HirId>>,
}

impl<'tcx> Visitor<'tcx> for RoleUses<'tcx> {
    fn visit_qpath(&mut self, path: &'tcx QPath<'tcx>, id: HirId, span: Span) {
        if !span.from_expansion()
            && let QPath::Resolved(_, resolved) = path
            && let Res::Local(local) = resolved.res
            && let Some(bindings) = &mut self.bindings
        {
            let _ = bindings.insert(local);
        }
        intravisit::walk_qpath(self, path, id);
    }

    fn visit_expr(&mut self, expr: &'tcx Expr<'tcx>) {
        if let Some(ty) = self.checked.expr_ty_opt(expr)
            && carries_tuple(ty)
        {
            self.bindings = None;
        }
        intravisit::walk_expr(self, expr);
    }
    fn visit_local(&mut self, local: &'tcx rustc_hir::LetStmt<'tcx>) {
        if matches!(local.pat.kind, PatKind::Wild) {
            self.bindings = None;
        }
        intravisit::walk_local(self, local);
    }
}

fn named_roles<'tcx>(
    checked: &'tcx TypeckResults<'tcx>,
    pattern: &'tcx Pat<'tcx>,
    body: &'tcx Expr<'tcx>,
) -> Option<()> {
    let PatKind::Tuple([left, right], rest) = pattern.kind else {
        return None;
    };
    if pattern.span.from_expansion() || rest.as_opt_usize().is_some() {
        return None;
    }
    let (left_name, left_id) = binding(checked, left)?;
    let (right_name, right_id) = binding(checked, right)?;
    if left_name == right_name {
        return None;
    }
    let mut uses = RoleUses {
        checked,
        bindings: Some(HashSet::new()),
    };
    uses.visit_expr(body);
    let bindings = uses.bindings?;
    if !bindings.contains(&left_id) || !bindings.contains(&right_id) {
        return None;
    }
    Some(())
}

fn from_lang_item(path: &QPath<'_>, definition: Option<DefId>) -> bool {
    let QPath::Resolved(_, resolved) = path else {
        return false;
    };
    definition == resolved.res.opt_def_id() && definition.is_some()
}

struct Reader<'tcx> {
    reference: &'tcx Expr<'tcx>,
    pattern: &'tcx Pat<'tcx>,
    body: &'tcx Expr<'tcx>,
}

fn for_reader<'tcx>(
    tcx: TyCtxt<'tcx>,
    expr: &'tcx Expr<'tcx>,
) -> Option<Reader<'tcx>> {
    let ExprKind::Match(input, [outer], MatchSource::ForLoopDesugar) =
        expr.kind
    else {
        return None;
    };
    let ExprKind::Call(into_iter, [receiver]) = input.kind else {
        return None;
    };
    let ExprKind::Path(ref path) = into_iter.kind else {
        return None;
    };
    if !from_lang_item(path, tcx.lang_items().into_iter_fn()) {
        return None;
    }
    let ExprKind::Loop(block, _, LoopSource::ForLoop, _) = outer.body.kind
    else {
        return None;
    };
    let [stmt] = block.stmts else { return None };
    let StmtKind::Expr(next) = stmt.kind else {
        return None;
    };
    let ExprKind::Match(_, [_, some], MatchSource::ForLoopDesugar) = next.kind
    else {
        return None;
    };
    let PatKind::Struct(ref variant, [field], None) = some.pat.kind else {
        return None;
    };
    if !from_lang_item(variant, tcx.lang_items().option_some_variant()) {
        return None;
    }
    Some(Reader {
        reference: receiver,
        pattern: field.pat,
        body: some.body,
    })
}

fn map_reader<'tcx>(
    tcx: TyCtxt<'tcx>,
    check: &TypeckResults<'tcx>,
    expr: &'tcx Expr<'tcx>,
) -> Option<Reader<'tcx>> {
    let ExprKind::MethodCall(_, receiver, [callback], _) = expr.kind else {
        return None;
    };
    if expr.span.from_expansion() || callback.span.from_expansion() {
        return None;
    }
    let method = check.type_dependent_def_id(expr.hir_id)?;
    if method.is_local()
        || tcx.crate_name(method.krate).as_str() != "core"
        || !matches!(
            tcx.def_path_str(method).as_str(),
            "core::array::<impl [T; N]>::map"
                | "std::array::<impl [T; N]>::map"
        )
    {
        return None;
    }
    let ExprKind::Closure(closure) = callback.kind else {
        return None;
    };
    let body = tcx.hir_body(closure.body);
    let [param] = body.params else { return None };
    Some(Reader {
        reference: receiver,
        pattern: param.pat,
        body: body.value,
    })
}

#[derive(Default)]
struct Uses {
    references: Vec<HirId>,
    readers: HashMap<HirId, Span>,
}

struct Scan<'tcx> {
    tcx: TyCtxt<'tcx>,
    uses: HashMap<LocalDefId, Uses>,
}

impl<'tcx> Scan<'tcx> {
    fn reader(&mut self, expr: &'tcx Expr<'tcx>) -> Option<()> {
        let check = self.tcx.typeck(expr.hir_id.owner.def_id);
        let Reader {
            reference,
            pattern,
            body,
        } = for_reader(self.tcx, expr)
            .or_else(|| map_reader(self.tcx, check, expr))?;
        let ExprKind::Path(ref path) = reference.kind else {
            return None;
        };
        let Res::Def(DefKind::Const, def) =
            check.qpath_res(path, reference.hir_id)
        else {
            return None;
        };
        let id = def.as_local()?;
        let uses = self.uses.get_mut(&id)?;
        if reference.span.from_expansion()
            || !check.expr_adjustments(reference).is_empty()
            || !matches!(check.expr_ty_opt(reference)?.kind(), ty::Array(..))
        {
            return None;
        }
        named_roles(
            self.tcx.typeck(pattern.hir_id.owner.def_id),
            pattern,
            body,
        )?;
        let _ = uses.readers.insert(reference.hir_id, reference.span);
        Some(())
    }
}

impl<'tcx> Visitor<'tcx> for Scan<'tcx> {
    type NestedFilter = nested_filter::All;

    fn maybe_tcx(&mut self) -> TyCtxt<'tcx> {
        self.tcx
    }

    fn visit_qpath(&mut self, path: &'tcx QPath<'tcx>, id: HirId, _span: Span) {
        if let QPath::Resolved(_, resolved) = path
            && let Res::Def(DefKind::Const, definition) = resolved.res
            && let Some(target) = definition.as_local()
            && let Some(uses) = self.uses.get_mut(&target)
        {
            uses.references.push(id);
        }
        intravisit::walk_qpath(self, path, id);
    }

    fn visit_expr(&mut self, expr: &'tcx Expr<'tcx>) {
        if matches!(
            expr.kind,
            ExprKind::Match(.., MatchSource::ForLoopDesugar)
                | ExprKind::MethodCall(..)
        ) && self.tcx.has_typeck_results(expr.hir_id.owner.def_id)
        {
            let _ = self.reader(expr);
        }
        intravisit::walk_expr(self, expr);
    }
}

pub(crate) fn single_readers(analysis: &mut Analysis<'_>) {
    let tcx = analysis.tcx;
    let candidates: HashMap<_, _> = tcx
        .hir_free_items()
        .filter_map(|item| {
            let id = item.owner_id.def_id;
            table(tcx, id).map(|table| (id, table))
        })
        .collect();
    if candidates.is_empty() {
        return;
    }
    let mut scan = Scan {
        tcx,
        uses: candidates.keys().map(|id| (*id, Uses::default())).collect(),
    };
    tcx.hir_walk_toplevel_module(&mut scan);
    for (id, table) in candidates {
        let Some(uses) = scan.uses.get(&id) else {
            continue;
        };
        let [only] = uses.references.as_slice() else {
            continue;
        };
        let Some(reader) = uses.readers.get(only) else {
            continue;
        };
        let name = table.name.to_string();
        analysis.record(
            (id, table.declaration),
            "private-table-declaration",
            name.clone(),
        );
        analysis.record((id, *reader), "private-table-reader", name.clone());
        for cell in table.rows {
            analysis.record((id, cell), "private-table-row", name.clone());
        }
    }
}
