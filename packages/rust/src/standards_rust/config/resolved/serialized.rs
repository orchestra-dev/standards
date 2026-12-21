use std::collections::{BTreeMap, HashMap};

use rustc_hir::{
    Body, Expr, ExprKind, HirId, MatchSource, PatKind, StmtKind,
    def::{DefKind, Res},
};
use rustc_middle::ty::{self, Ty, TyCtxt, TypeckResults};
use rustc_span::{Symbol, def_id::DefId, sym};

use crate::analysis::{Call, initializers};

pub(crate) type Encoders = BTreeMap<String, usize>;

fn is_bytes(tcx: TyCtxt<'_>, ty: Ty<'_>) -> bool {
    let ty::Adt(def, args) = ty.kind() else {
        return false;
    };
    tcx.is_diagnostic_item(sym::Vec, def.did())
        && matches!(args.type_at(0).kind(), ty::Uint(ty::UintTy::U8))
}

fn returns_bytes(tcx: TyCtxt<'_>, ty: Ty<'_>) -> bool {
    if let ty::Adt(def, args) = ty.kind()
        && tcx.is_diagnostic_item(sym::Result, def.did())
    {
        return is_bytes(tcx, args.type_at(0));
    }
    is_bytes(tcx, ty)
}

pub(crate) fn success<'tcx>(
    tcx: TyCtxt<'tcx>,
    checked: &TypeckResults<'tcx>,
    expr: &'tcx Expr<'tcx>,
) -> &'tcx Expr<'tcx> {
    let value = expr.peel_blocks().peel_drop_temps();
    if let Some(call) = Call::resolved(checked, value)
        && matches!(tcx.def_kind(call.def), DefKind::Ctor(..))
        && tcx.lang_items().result_ok_variant() == tcx.opt_parent(call.def)
        && let [inner] = call.args
    {
        return inner.peel_blocks();
    }
    value
}

fn serialize(tcx: TyCtxt<'_>, def: DefId) -> bool {
    let Some(owner) = tcx.trait_of_assoc(def) else {
        return false;
    };
    !owner.is_local()
        && matches!(
            tcx.crate_name(owner.krate).as_str(),
            "serde" | "serde_core"
        )
        && tcx.item_name(owner).as_str() == "Serialize"
        && tcx.item_name(def).as_str() == "serialize"
}

fn encoder(tcx: TyCtxt<'_>, def: DefId, known: &Encoders) -> Option<usize> {
    if !def.is_local()
        && tcx.crate_name(def.krate).as_str() == "serde_json"
        && matches!(tcx.item_name(def).as_str(), "to_vec" | "to_vec_pretty")
        && tcx.item_name(tcx.parent(def)).as_str() == "ser"
    {
        return Some(0);
    }
    known.get(&tcx.def_path_hash(def).0.to_hex()).copied()
}

fn concat(tcx: TyCtxt<'_>, def: DefId) -> bool {
    let Some(implementation) = tcx.impl_of_assoc(def) else {
        return false;
    };
    matches!(tcx.get_diagnostic_item(sym::Vec), Some(vec) if vec.krate == def.krate)
        && tcx.item_name(def).as_str() == "concat"
        && matches!(
            tcx.type_of(implementation)
                .instantiate_identity()
                .skip_norm_wip()
                .kind(),
            ty::Slice(_)
        )
}

pub(crate) struct Flow<'a, 'tcx> {
    tcx: TyCtxt<'tcx>,
    checked: &'tcx TypeckResults<'tcx>,
    bindings: HashMap<HirId, &'tcx Expr<'tcx>>,
    known: &'a Encoders,
}

impl<'a, 'tcx> Flow<'a, 'tcx> {
    pub(crate) fn new(
        tcx: TyCtxt<'tcx>,
        body: &'tcx Body<'tcx>,
        known: &'a Encoders,
    ) -> Self {
        Self {
            tcx,
            checked: tcx.typeck_body(body.id()),
            bindings: initializers(body),
            known,
        }
    }

    fn local(&self, value: &'tcx Expr<'tcx>) -> Option<HirId> {
        let ExprKind::Path(ref path) = value.kind else {
            return None;
        };
        let Res::Local(id) = self.checked.qpath_res(path, value.hir_id) else {
            return None;
        };
        Some(id)
    }

    fn operand(&self, value: &'tcx Expr<'tcx>) -> Option<&'tcx Expr<'tcx>> {
        if let Some(local) = self.local(value) {
            return self.bindings.get(&local).copied();
        }
        if let ExprKind::Match(branch, _, MatchSource::TryDesugar(_)) =
            value.kind
            && let ExprKind::Call(_, [operand]) = branch.kind
            && let ty::Adt(def, _) = self.checked.expr_ty(operand).kind()
            && self.tcx.is_diagnostic_item(sym::Result, def.did())
        {
            return Some(operand);
        }
        let call = Call::resolved(self.checked, value)?;
        if call.inherent(self.tcx, sym::Result, Symbol::intern("map_err")) {
            return call.first();
        }
        None
    }

    fn source(&self, expr: &'tcx Expr<'tcx>) -> &'tcx Expr<'tcx> {
        let mut value = success(self.tcx, self.checked, expr).peel_borrows();
        while let Some(inner) = self.operand(value) {
            value = success(self.tcx, self.checked, inner).peel_borrows();
        }
        value
    }

    fn input(&self, call: &Call<'tcx>) -> Option<HirId> {
        let index = encoder(self.tcx, call.def, self.known)?;
        let input = call.receiver.into_iter().chain(call.args).nth(index)?;
        self.local(self.source(input))
    }

    pub(crate) fn encoded(&self, expr: &'tcx Expr<'tcx>) -> Option<HirId> {
        let value = self.source(expr);
        let call = Call::resolved(self.checked, value)?;
        if concat(self.tcx, call.def)
            && let ExprKind::Array(parts) = self.source(call.first()?).kind
        {
            return parts.iter().find_map(|part| self.encoded(part));
        }
        self.input(&call)
    }

    fn writes_buffer(&self, expr: &'tcx Expr<'tcx>, output: HirId) -> bool {
        let value = self.source(expr);
        let refers = |field: &rustc_hir::ExprField<'tcx>| {
            self.local(field.expr.peel_borrows()) == Some(output)
        };
        if let ExprKind::Struct(_, fields, _) = value.kind {
            return fields.iter().any(refers);
        }
        if let Some(call) = Call::resolved(self.checked, value)
            && !call.def.is_local()
            && self.tcx.crate_name(call.def.krate).as_str() == "serde_json"
            && self.tcx.item_name(call.def).as_str() == "new"
            && let ty::Adt(owner, _) = self.checked.expr_ty(value).kind()
            && owner.did().krate == call.def.krate
            && self.tcx.item_name(owner.did()).as_str() == "Serializer"
            && self.tcx.item_name(self.tcx.parent(owner.did())).as_str()
                == "ser"
            && let [writer] = call.args
        {
            return self.local(writer.peel_borrows()) == Some(output);
        }
        self.local(value) == Some(output)
    }

    fn serializer_input(&self, body: &'tcx Body<'tcx>) -> Option<HirId> {
        let output = self.local(self.source(body.value))?;
        let ExprKind::Block(block, _) = body.value.kind else {
            return None;
        };
        let StmtKind::Semi(expr) = block.stmts.last()?.kind else {
            return None;
        };
        let call = Call::resolved(self.checked, self.source(expr))?;
        if !serialize(self.tcx, call.def)
            || !self.writes_buffer(call.args.last()?, output)
        {
            return None;
        }
        self.local(self.source(call.first()?))
    }

    fn parameter(&self, body: &'tcx Body<'tcx>) -> Option<usize> {
        let input = self
            .encoded(body.value)
            .or_else(|| self.serializer_input(body))?;
        body.params.iter().position(|parameter| {
            matches!(parameter.pat.kind, PatKind::Binding(mode, id, _, None) if id == input && !mode.1.is_mut())
        })
    }
}

pub(crate) fn encoders(tcx: TyCtxt<'_>, known: &mut Encoders) -> Encoders {
    let mut pending = Vec::new();
    for owner in tcx.hir_body_owners() {
        if matches!(tcx.def_kind(owner), DefKind::Fn | DefKind::AssocFn)
            && tcx.has_typeck_results(owner)
            && returns_bytes(
                tcx,
                tcx.fn_sig(owner)
                    .instantiate_identity()
                    .skip_binder()
                    .output(),
            )
        {
            pending.push(owner);
        }
    }
    let mut found = Encoders::new();
    loop {
        let before = pending.len();
        pending.retain(|&owner| {
            let body = tcx.hir_body_owned_by(owner);
            let flow = Flow::new(tcx, body, known);
            let key = tcx.def_path_hash(owner.to_def_id()).0.to_hex();
            unresolved(key, flow.parameter(body), known, &mut found)
        });
        if pending.len() == before {
            return found;
        }
    }
}

fn unresolved(
    key: String,
    parameter: Option<usize>,
    known: &mut Encoders,
    found: &mut Encoders,
) -> bool {
    let Some(index) = parameter else {
        return true;
    };
    let _ = known.insert(key.clone(), index);
    let _ = found.insert(key, index);
    false
}
