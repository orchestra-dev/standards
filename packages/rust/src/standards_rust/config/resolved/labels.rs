use std::collections::{HashMap, HashSet};

use rustc_ast::LitKind;
use rustc_hir::{
    Expr, ExprKind, HirId, Node, Pat, PatKind, StructTailExpr,
    def::{DefKind, Res},
    intravisit::{self, Visitor},
};
use rustc_middle::ty::{self, Ty, TyCtxt, TypeckResults};
use rustc_span::{
    Span, Symbol,
    def_id::{DefId, LocalDefId},
};

use crate::analysis::{Analysis, Call};

fn fixed(value: Ty<'_>) -> bool {
    matches!(value.kind(), ty::Ref(lifetime, inner, rustc_hir::Mutability::Not)
        if lifetime.is_static() && inner.is_str())
}

fn immutable_binding(pat: &Pat<'_>) -> Option<HirId> {
    if let PatKind::Binding(mode, id, _, None) = pat.kind
        && !mode.1.is_mut()
    {
        return Some(id);
    }
    None
}

fn string_literal(expr: &Expr<'_>) -> bool {
    !expr.span.from_expansion()
        && matches!(expr.kind, ExprKind::Lit(lit) if matches!(lit.node, LitKind::Str(..)))
}

fn private(tcx: TyCtxt<'_>, id: LocalDefId) -> bool {
    let node = tcx.hir_node_by_def_id(id);
    if let Node::Item(item) = node {
        return item.vis_span.is_empty();
    }
    matches!(node, Node::ImplItem(item)
        if matches!(item.vis_span(), Some(span) if span.is_empty()))
}

#[derive(Default)]
struct Uses {
    sources: Vec<Source>,
    reads: usize,
    validity: Validity,
}

#[derive(Default)]
enum Validity {
    #[default]
    Candidate,
    Rejected,
}

enum Source {
    Literal,
    Binding(HirId),
    Unknown,
}

struct Parameter {
    owner: LocalDefId,
    position: usize,
    span: Span,
    uses: Uses,
}

#[derive(Default)]
struct Labels {
    fields: HashMap<DefId, Uses>,
    parameters: HashMap<HirId, Parameter>,
    inputs: HashMap<DefId, Vec<HirId>>,
    fixed_columns: HashSet<HirId>,
}

impl Labels {
    fn field(&mut self, tcx: TyCtxt<'_>, id: LocalDefId) {
        let Node::Field(field) = tcx.hir_node_by_def_id(id) else {
            return;
        };
        if field.is_positional()
            || !field.vis_span.is_empty()
            || field.ty.span.from_expansion()
        {
            return;
        }
        let parent = tcx.local_parent(id);
        if tcx.def_kind(parent) == DefKind::Struct
            && private(tcx, parent)
            && fixed(tcx.type_of(id).instantiate_identity().skip_norm_wip())
        {
            let _ = self.fields.entry(id.to_def_id()).or_default();
        }
    }

    fn reject_field(&mut self, id: DefId) {
        if let Some(uses) = self.fields.get_mut(&id) {
            uses.validity = Validity::Rejected;
        }
    }

    fn initialize_field(&mut self, id: DefId, source: Source) {
        if let Some(uses) = self.fields.get_mut(&id) {
            uses.sources.push(source);
        }
    }

    fn signature(&mut self, tcx: TyCtxt<'_>, owner: LocalDefId) {
        if !private(tcx, owner) || !tcx.has_typeck_results(owner) {
            return;
        }
        let Some(decl) = tcx.hir_node_by_def_id(owner).fn_decl() else {
            return;
        };
        let sig = tcx.fn_sig(owner).instantiate_identity().skip_binder();
        let body = tcx.hir_body_owned_by(owner);
        let inputs =
            body.params
                .iter()
                .enumerate()
                .filter_map(|(position, param)| {
                    Self::parameter(
                        owner,
                        position,
                        param.pat,
                        (
                            decl.inputs.get(position)?.span,
                            *sig.inputs().get(position)?,
                        ),
                    )
                });
        for (id, input) in inputs {
            self.inputs.entry(owner.to_def_id()).or_default().push(id);
            let _ = self.parameters.insert(id, input);
        }
    }

    fn parameter(
        owner: LocalDefId,
        position: usize,
        pat: &Pat<'_>,
        input: (Span, Ty<'_>),
    ) -> Option<(HirId, Parameter)> {
        let id = immutable_binding(pat)?;
        let (span, value) = input;
        if span.from_expansion() || !fixed(value) {
            return None;
        }
        Some((
            id,
            Parameter {
                owner,
                position,
                span,
                uses: Uses::default(),
            },
        ))
    }

    fn proven(&self, uses: &Uses, chain: &mut HashSet<HirId>) -> bool {
        matches!(uses.validity, Validity::Candidate)
            && !uses.sources.is_empty()
            && uses
                .sources
                .iter()
                .all(|source| self.proven_source(source, chain))
    }

    fn proven_source(
        &self,
        source: &Source,
        chain: &mut HashSet<HirId>,
    ) -> bool {
        match source {
            Source::Literal => true,
            Source::Unknown => false,
            Source::Binding(id) => {
                self.fixed_columns.contains(id)
                    || matches!(self.parameters.get(id), Some(param)
                        if param.uses.reads == 1
                            && chain.insert(*id)
                            && self.proven(&param.uses, chain))
            }
        }
    }
}

struct Scan<'a, 'tcx> {
    tcx: TyCtxt<'tcx>,
    checked: &'tcx TypeckResults<'tcx>,
    labels: &'a mut Labels,
}

impl<'tcx> Scan<'_, 'tcx> {
    fn source(&self, input: Option<&'tcx Expr<'tcx>>) -> Source {
        let Some(expr) = input else {
            return Source::Unknown;
        };
        if string_literal(expr) {
            return Source::Literal;
        }
        if let ExprKind::Path(ref path) = expr.kind
            && let Res::Local(id) = self.checked.qpath_res(path, expr.hir_id)
        {
            return Source::Binding(id);
        }
        Source::Unknown
    }

    fn formatting(&self, expr: &Expr<'_>) -> bool {
        let Node::Expr(parent) = self.tcx.parent_hir_node(expr.hir_id) else {
            return false;
        };
        if !matches!(parent.kind, ExprKind::AddrOf(..)) {
            return false;
        }
        let mut span = parent.span;
        while span.from_expansion() && !self.format_expansion(span) {
            span = span.ctxt().outer_expn_data().call_site;
        }
        span.from_expansion()
    }

    fn format_expansion(&self, span: Span) -> bool {
        matches!(span.ctxt().outer_expn_data().macro_def_id, Some(id)
            if self.tcx.is_diagnostic_item(Symbol::intern("format_macro"), id))
    }

    fn columns(&mut self, expr: &'tcx Expr<'tcx>) {
        let Some(map) = Call::resolved(self.checked, expr) else {
            return;
        };
        let (Some(iterator), [mapper]) = (map.receiver, map.args) else {
            return;
        };
        if !self
            .tcx
            .is_diagnostic_item(rustc_span::sym::IteratorMap, map.def)
        {
            return;
        }
        let Some(iter) = Call::resolved(self.checked, iterator) else {
            return;
        };
        let Some(array) = iter.receiver else { return };
        let Some(trait_id) = self.tcx.trait_of_assoc(iter.def) else {
            return;
        };
        if !self
            .tcx
            .is_diagnostic_item(rustc_span::sym::IntoIterator, trait_id)
        {
            return;
        }
        let ExprKind::Array(rows) = array.kind else {
            return;
        };
        let ExprKind::Closure(closure) = mapper.kind else {
            return;
        };
        let [param] = self.tcx.hir_body(closure.body).params else {
            return;
        };
        let PatKind::Tuple(parts, rest) = param.pat.kind else {
            return;
        };
        if rows.is_empty() || rest.as_opt_usize().is_some() {
            return;
        }
        let literal_bindings =
            parts.iter().enumerate().filter_map(|(index, part)| {
                Self::literal_binding(rows, index, part)
            });
        self.labels.fixed_columns.extend(literal_bindings);
    }

    fn literal_binding(
        rows: &[Expr<'_>],
        index: usize,
        part: &Pat<'_>,
    ) -> Option<HirId> {
        let id = immutable_binding(part)?;
        if rows.iter().all(|row| Self::literal_column(row, index)) {
            return Some(id);
        }
        None
    }

    fn literal_column(row: &Expr<'_>, index: usize) -> bool {
        let ExprKind::Tup(values) = row.kind else {
            return false;
        };
        matches!(values.get(index), Some(value) if string_literal(value))
    }

    fn call(&mut self, callee: &'tcx Expr<'tcx>, id: DefId) {
        let Some(inputs) = self.labels.inputs.get(&id) else {
            return;
        };
        let direct = self.direct_arguments(callee);
        for param in inputs {
            let position = self.labels.parameters[param].position;
            let source =
                self.source(direct.and_then(|args| args.get(position)));
            Self::add_argument(&mut self.labels.parameters, *param, source);
        }
    }

    fn add_argument(
        parameters: &mut HashMap<HirId, Parameter>,
        id: HirId,
        source: Source,
    ) {
        if let Some(param) = parameters.get_mut(&id) {
            param.uses.sources.push(source);
        }
    }

    fn direct_arguments(
        &self,
        callee: &Expr<'_>,
    ) -> Option<&'tcx [Expr<'tcx>]> {
        let Node::Expr(parent) = self.tcx.parent_hir_node(callee.hir_id) else {
            return None;
        };
        if let ExprKind::Call(target, args) = parent.kind
            && target.hir_id == callee.hir_id
        {
            return Some(args);
        }
        None
    }

    fn reject_pattern_fields(&mut self, pat: &'tcx Pat<'tcx>) {
        if !matches!(pat.kind, PatKind::Struct(..)) {
            return;
        }
        let ty::Adt(record, _) = self.checked.pat_ty(pat).peel_refs().kind()
        else {
            return;
        };
        if !record.is_struct() {
            return;
        }
        for field in &record.non_enum_variant().fields {
            self.labels.reject_field(field.did);
        }
    }

    fn initialize_fields(
        &mut self,
        expr: &'tcx Expr<'tcx>,
        fields: &'tcx [rustc_hir::ExprField<'tcx>],
        tail: StructTailExpr<'tcx>,
    ) {
        let ty::Adt(record, _) = self.checked.expr_ty(expr).kind() else {
            return;
        };
        if !record.is_struct() {
            return;
        }
        for field in &record.non_enum_variant().fields {
            self.initialize_field(field, fields, tail);
        }
    }

    fn initialize_field(
        &mut self,
        field: &ty::FieldDef,
        fields: &'tcx [rustc_hir::ExprField<'tcx>],
        tail: StructTailExpr<'tcx>,
    ) {
        if !self.labels.fields.contains_key(&field.did) {
            return;
        }
        if !matches!(tail, StructTailExpr::None) {
            self.labels.reject_field(field.did);
        }
        let init = fields.iter().find(|init| init.ident.name == field.name);
        let source = self.source(init.map(|entry| entry.expr));
        self.labels.initialize_field(field.did, source);
    }

    fn read_field(&mut self, expr: &'tcx Expr<'tcx>, base: &'tcx Expr<'tcx>) {
        let ty::Adt(record, _) =
            self.checked.expr_ty_adjusted(base).peel_refs().kind()
        else {
            return;
        };
        if !record.is_struct() {
            return;
        }
        let Some(index) = self.checked.opt_field_index(expr.hir_id) else {
            return;
        };
        let Some(field) = record.non_enum_variant().fields.get(index) else {
            return;
        };
        let diagnostic = self.formatting(expr);
        let Some(uses) = self.labels.fields.get_mut(&field.did) else {
            return;
        };
        uses.reads += 1;
        if !diagnostic {
            uses.validity = Validity::Rejected;
        }
    }

    fn method_call(&mut self, expr: &'tcx Expr<'tcx>) {
        self.columns(expr);
        let Some(id) = self.checked.type_dependent_def_id(expr.hir_id) else {
            return;
        };
        let Some(inputs) = self.labels.inputs.get(&id) else {
            return;
        };
        for key in inputs {
            Self::reject_parameter(&mut self.labels.parameters, *key);
        }
    }

    fn reject_parameter(parameters: &mut HashMap<HirId, Parameter>, id: HirId) {
        if let Some(param) = parameters.get_mut(&id) {
            param.uses.validity = Validity::Rejected;
        }
    }

    fn path(&mut self, expr: &'tcx Expr<'tcx>, resolution: Res) {
        if let Res::Local(id) = resolution
            && let Some(param) = self.labels.parameters.get_mut(&id)
        {
            param.uses.reads += 1;
        }
        if let Res::Def(_, id) = resolution {
            self.call(expr, id);
        }
    }
}

impl<'tcx> Visitor<'tcx> for Scan<'_, 'tcx> {
    fn visit_pat(&mut self, pat: &'tcx Pat<'tcx>) {
        self.reject_pattern_fields(pat);
        intravisit::walk_pat(self, pat);
    }

    fn visit_expr(&mut self, expr: &'tcx Expr<'tcx>) {
        if let ExprKind::Struct(_, fields, tail) = expr.kind {
            self.initialize_fields(expr, fields, tail);
        }
        if let ExprKind::Field(base, _) = expr.kind {
            self.read_field(expr, base);
        }
        if matches!(expr.kind, ExprKind::MethodCall(..)) {
            self.method_call(expr);
        }
        if let ExprKind::Path(ref path) = expr.kind {
            self.path(expr, self.checked.qpath_res(path, expr.hir_id));
        }
        intravisit::walk_expr(self, expr);
    }
}

fn scan_bodies(tcx: TyCtxt<'_>, labels: &mut Labels) {
    for owner in tcx.hir_body_owners() {
        if !tcx.has_typeck_results(owner) {
            continue;
        }
        let body = tcx.hir_body_owned_by(owner);
        Scan {
            tcx,
            checked: tcx.typeck_body(body.id()),
            labels,
        }
        .visit_body(body);
    }
}

pub(crate) fn declarations(analysis: &mut Analysis<'_>) {
    let tcx = analysis.tcx;
    let mut labels = Labels::default();
    for id in tcx.iter_local_def_id() {
        if tcx.def_kind(id) == DefKind::Field {
            labels.field(tcx, id);
        }
    }
    for owner in tcx.hir_body_owners() {
        if matches!(tcx.def_kind(owner), DefKind::Fn | DefKind::AssocFn) {
            labels.signature(tcx, owner);
        }
    }
    if tcx.sess.opts.test && !labels.fields.is_empty() {
        scan_bodies(tcx, &mut labels);
    }
    let mut accepted = HashSet::new();
    for (&field, uses) in &labels.fields {
        let Some(id) = field.as_local() else { continue };
        let Node::Field(decl) = tcx.hir_node_by_def_id(id) else {
            continue;
        };
        let mut parameters = HashSet::new();
        let valid = uses.reads > 0 && labels.proven(uses, &mut parameters);
        let rule = if valid {
            "diagnostic-label"
        } else {
            "other-label"
        };
        analysis.record(
            (id, decl.ty.span),
            rule,
            "Static string field use".into(),
        );
        if valid {
            accepted.extend(parameters);
        }
    }
    for (id, param) in labels.parameters {
        let rule = if accepted.contains(&id) {
            "diagnostic-label"
        } else {
            "other-label"
        };
        analysis.record(
            (param.owner, param.span),
            rule,
            "Static string input".into(),
        );
    }
}
