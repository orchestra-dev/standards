use rustc_ast::{BindingMode, LitKind};
use rustc_hir::{
    ConstArg, ConstArgKind, Expr, ExprKind, HirId, LoopSource, MatchSource,
    Node, Pat, PatKind, TyKind,
    def::{DefKind, Res},
    def_id::LocalDefId,
};
use rustc_middle::ty::{self, Ty, TyCtxt, TypeckResults, adjustment};
use rustc_span::{
    Span,
    hygiene::{DesugaringKind, ExpnKind},
    sym,
};

use crate::analysis::{Body, Call};

pub(crate) const PROOF: &str = "finite-native-index-proof";

enum Ordinal {
    Map(u64),
    Search(u64),
    Loop(u64),
}

impl Ordinal {
    const fn largest(&self) -> u64 {
        match *self {
            Self::Map(value) | Self::Search(value) | Self::Loop(value) => value,
        }
    }

    const fn source(&self) -> &'static str {
        match self {
            Self::Map(_) => "map",
            Self::Search(_) => "find",
            Self::Loop(_) => "loop",
        }
    }
}

enum Access {
    Scalar,
    Prefix,
}

enum Item {
    Value,
    First,
}

enum PlaceUse {
    Write,
    Projection(HirId),
    Read,
}

pub(crate) struct Witness {
    ordinal: Ordinal,
    width: u64,
    access: Access,
}

impl Witness {
    pub(crate) fn evidence(
        &self,
        digest: rustc_span::SourceFileHash,
    ) -> String {
        let producer = self.ordinal.source();
        let access = match self.access {
            Access::Scalar => "scalar",
            Access::Prefix => "prefix",
        };
        let largest = self.ordinal.largest();
        let width = self.width;
        format!("{digest}|{producer}|{access}|{largest}|{width}")
    }
}

struct Origin<'tcx> {
    tcx: TyCtxt<'tcx>,
    owner: LocalDefId,
    checked: &'tcx TypeckResults<'tcx>,
    source: Span,
}

fn bare<'hir>(expr: &'hir Expr<'hir>) -> &'hir Expr<'hir> {
    if let ExprKind::DropTemps(value) | ExprKind::Use(value, _) = expr.kind {
        bare(value)
    } else {
        expr
    }
}

fn is_usize(value: Ty<'_>) -> bool {
    matches!(value.kind(), ty::Uint(ty::UintTy::Usize))
}

fn literal(expr: &Expr<'_>) -> Option<u64> {
    let ExprKind::Lit(token) = expr.kind else {
        return None;
    };
    let LitKind::Int(value, _) = token.node else {
        return None;
    };
    u64::try_from(value.get()).ok()
}

fn pattern_borrows_mut(pattern: &Pat<'_>) -> bool {
    let mut borrows = false;
    pattern.walk_always(|pat| {
        borrows |=
            matches!(pat.kind, PatKind::Binding(BindingMode::REF_MUT, _, _, _));
    });
    borrows
}

const fn parent_expr(node: Node<'_>) -> Option<&Expr<'_>> {
    let Node::Expr(parent) = node else {
        return None;
    };
    Some(parent)
}

fn place_use(parent: &Expr<'_>, place: HirId) -> PlaceUse {
    if matches!(parent.kind,
        ExprKind::Match(value, arms, _) if value.hir_id == place && arms.iter().any(|arm| pattern_borrows_mut(arm.pat)))
        || matches!(parent.kind,
        ExprKind::AddrOf(_, rustc_hir::Mutability::Mut, value)
        | ExprKind::Assign(value, _, _)
        | ExprKind::AssignOp(_, value, _) if value.hir_id == place)
    {
        return PlaceUse::Write;
    }
    if matches!(parent.kind,
        ExprKind::Field(value, _) | ExprKind::Index(value, _, _)
        | ExprKind::Unary(rustc_hir::UnOp::Deref, value)
        | ExprKind::DropTemps(value) if value.hir_id == place)
    {
        return PlaceUse::Projection(parent.hir_id);
    }
    PlaceUse::Read
}

impl<'tcx> Origin<'tcx> {
    fn enclosing(&self, owner: LocalDefId) -> Self {
        Self {
            owner,
            checked: self.tcx.typeck(owner),
            ..*self
        }
    }

    fn is_written(&self, span: Span) -> bool {
        if span.is_dummy() {
            return false;
        }
        let map = self.tcx.sess.source_map();
        let file = map.lookup_source_file(self.source.lo());
        file.contains(span.lo())
            && file.contains(span.hi())
            && span.macro_backtrace().all(|expansion| {
                matches!(
                    expansion.kind,
                    ExpnKind::Desugaring(
                        DesugaringKind::RangeExpr | DesugaringKind::ForLoop
                    )
                )
            })
    }

    fn resolution(&self, expr: &Expr<'_>) -> Option<Res> {
        let ExprKind::Path(ref path) = expr.kind else {
            return None;
        };
        Some(self.checked.qpath_res(path, expr.hir_id))
    }

    fn is_core(&self, call: &Call<'_>) -> bool {
        let def = call.def;
        !def.is_local()
            && self.tcx.crate_name(def.krate) == sym::core
            && matches!(self.tcx.lang_items().iterator_trait(), Some(item) if item.krate == def.krate)
    }

    fn iterator(
        &self,
        expr: &'tcx Expr<'tcx>,
    ) -> Option<(Call<'tcx>, rustc_span::Symbol)> {
        let call = Call::resolved(self.checked, expr)?;
        if !self.is_core(&call)
            || self.tcx.trait_of_assoc(call.def)
                != self.tcx.lang_items().iterator_trait()
        {
            return None;
        }
        let name = self.tcx.item_name(call.def);
        Some((call, name))
    }

    fn has_native_adjustments(&self, expr: &Expr<'_>) -> bool {
        self.checked.expr_adjustments(expr).iter().all(|adjust| {
            matches!(
                adjust.kind,
                adjustment::Adjust::Deref(adjustment::DerefAdjustKind::Builtin)
                    | adjustment::Adjust::Borrow(_)
                    | adjustment::Adjust::Pointer(
                        adjustment::PointerCoercion::Unsize
                    )
            )
        })
    }

    fn is_array_method(&self, call: &Call<'_>, expected: &str) -> bool {
        let Some(implementation) = self.tcx.impl_of_assoc(call.def) else {
            return false;
        };
        if !self.is_core(call)
            || self.tcx.trait_of_assoc(call.def).is_some()
            || self.tcx.item_name(call.def).as_str() != expected
        {
            return false;
        }
        let receiver = self
            .tcx
            .type_of(implementation)
            .instantiate_identity()
            .skip_norm_wip();
        matches!(receiver.kind(), ty::Array(..) | ty::Slice(..))
    }

    fn native_width(&self, expr: &Expr<'tcx>) -> Option<u64> {
        let ty::Array(_, length) =
            self.checked.expr_ty(expr).peel_refs().kind()
        else {
            return None;
        };
        if !self.is_written(expr.span) || !self.has_native_adjustments(expr) {
            return None;
        }
        let compiled = length.try_to_target_usize(self.tcx)?;
        let written = if let Some(Res::Local(id)) = self.resolution(expr) {
            self.local_width(id)?
        } else {
            self.array_syntax(expr)?
        };
        if compiled == written {
            Some(compiled)
        } else {
            None
        }
    }

    fn local_width(&self, id: HirId) -> Option<u64> {
        let owner = self.tcx.hir_enclosing_body_owner(id);
        let outside = self.enclosing(owner);
        let (_, node) = self.tcx.hir_parent_iter(id).next()?;
        if let Node::LetStmt(local) = node
            && local.pat.hir_id == id
        {
            return outside.let_width(local);
        }
        if matches!(node, Node::Param(param) if param.pat.hir_id == id) {
            return outside.parameter_width(id);
        }
        None
    }

    fn let_width(&self, local: &rustc_hir::LetStmt<'tcx>) -> Option<u64> {
        match local.ty {
            Some(annotation) => self.type_width(annotation),
            None => self.array_syntax(local.init?),
        }
    }

    fn parameter_width(&self, id: HirId) -> Option<u64> {
        let declared = self.tcx.hir_fn_decl_by_hir_id(
            self.tcx.local_def_id_to_hir_id(self.owner),
        )?;
        let body = self.tcx.hir_body_owned_by(self.owner);
        let (_, annotation) = body
            .params
            .iter()
            .zip(declared.inputs)
            .find(|(param, _)| param.pat.hir_id == id)?;
        self.type_width(annotation)
    }

    fn type_width(&self, annotation: &rustc_hir::Ty<'_>) -> Option<u64> {
        if !self.is_written(annotation.span) {
            return None;
        }
        if let TyKind::Ref(_, inner, _) = annotation.kind {
            return self.type_width(inner);
        }
        let TyKind::Array(_, length) = annotation.kind else {
            return None;
        };
        self.literal_length(length)
    }

    fn literal_length(&self, length: &ConstArg<'_>) -> Option<u64> {
        if !self.is_written(length.span) {
            return None;
        }
        if let ConstArgKind::Literal {
            lit: LitKind::Int(value, _),
            negated: false,
        } = length.kind
        {
            return u64::try_from(value.get()).ok();
        }
        let ConstArgKind::Anon(value) = length.kind else {
            return None;
        };
        literal(self.tcx.hir_body(value.body).value)
    }

    fn array_syntax(&self, expr: &Expr<'tcx>) -> Option<u64> {
        if !self.is_written(expr.span) {
            return None;
        }
        if let ExprKind::Array(values) = expr.kind {
            return u64::try_from(values.len()).ok();
        }
        let ExprKind::Repeat(_, length) = expr.kind else {
            return None;
        };
        self.literal_length(length)
    }

    fn is_immutable(&self, pattern: &Pat<'_>, id: HirId) -> bool {
        self.is_written(pattern.span)
            && matches!(pattern.kind, PatKind::Binding(BindingMode::NONE, key, _, None) if key == id)
            && self.checked.pat_binding_modes().get(id)
                == Some(&BindingMode::NONE)
    }

    fn is_first_field(&self, pattern: &Pat<'_>, id: HirId) -> bool {
        matches!(pattern.kind, PatKind::Tuple([first, _], rest)
            if rest.as_opt_usize().is_none() && self.is_immutable(first, id))
    }

    fn constant(&self, expr: &Expr<'_>) -> Option<(Self, &'tcx Expr<'tcx>)> {
        let Res::Def(DefKind::Const, def) = self.resolution(expr)? else {
            return None;
        };
        let owner = def.as_local()?;
        if self.tcx.generics_of(def).count() != 0 {
            return None;
        }
        let value = bare(self.tcx.hir_maybe_body_owned_by(owner)?.value);
        if self.is_written(value.span) {
            Some((self.enclosing(owner), value))
        } else {
            None
        }
    }

    fn scalar(&self, expr: &Expr<'_>) -> Option<u64> {
        if !self.is_written(expr.span) || !is_usize(self.checked.expr_ty(expr))
        {
            return None;
        }
        if let Some(number) = literal(expr) {
            return Some(number);
        }
        let (_, value) = self.constant(expr)?;
        literal(value)
    }

    fn constant_keys(&self, expr: &'tcx Expr<'tcx>, fuel: u8) -> Option<u64> {
        let remaining = fuel.checked_sub(1)?;
        let ty::Array(element, _) = self.checked.expr_ty(expr).kind() else {
            return None;
        };
        if !is_usize(*element) || !self.is_written(expr.span) {
            return None;
        }
        if let ExprKind::Array([first, rest @ ..]) = expr.kind {
            return self.largest_key(first, rest);
        }
        let (origin, value) = self.constant(expr)?;
        origin.constant_keys(value, remaining)
    }

    fn largest_key(&self, first: &Expr<'_>, rest: &[Expr<'_>]) -> Option<u64> {
        rest.iter().try_fold(self.scalar(first)?, |largest, value| {
            Some(largest.max(self.scalar(value)?))
        })
    }

    fn range_cap(&self, expr: &'tcx Expr<'tcx>) -> Option<u64> {
        if let Some(number) = self.scalar(expr) {
            return Some(number);
        }
        let call = Call::resolved(self.checked, expr)?;
        if !self.is_written(expr.span)
            || !self.is_array_method(&call, "len")
            || !call.args.is_empty()
        {
            return None;
        }
        self.native_width(call.receiver?)
    }

    fn range(&self, value: &'tcx Expr<'tcx>) -> Option<u64> {
        let expr = bare(value);
        if !self.is_written(expr.span) {
            return None;
        }
        let ty::Adt(range, args) = self.checked.expr_ty(expr).kind() else {
            return None;
        };
        let language = self.tcx.lang_items();
        if !matches!(
            self.tcx.item_name(range.did()).as_str(),
            "Range" | "RangeInclusive"
        ) || range.did().is_local()
            || range.did().krate != language.iterator_trait()?.krate
            || !is_usize(args.type_at(0))
        {
            return None;
        }
        if language.range_struct() == Some(range.did())
            && let ExprKind::Struct(
                _,
                [start, end],
                rustc_hir::StructTailExpr::None,
            ) = expr.kind
            && start.ident.name.as_str() == "start"
            && end.ident.name.as_str() == "end"
        {
            let largest = self.range_cap(end.expr)?.checked_sub(1)?;
            return self.admitted_end(start.expr, largest);
        }
        if self.tcx.item_name(range.did()).as_str() == "RangeInclusive"
            && let ExprKind::Call(_, [start, end]) = expr.kind
            && self.is_written(start.span)
            && self.is_written(end.span)
            && let Some(call) = Call::resolved(self.checked, expr)
            && language.range_inclusive_new_method() == Some(call.def)
        {
            return self.admitted_end(start, self.range_cap(end)?);
        }
        None
    }

    fn admitted_end(&self, start: &Expr<'_>, largest: u64) -> Option<u64> {
        if !self.is_written(start.span)
            || matches!(self.scalar(start), Some(first) if first > largest)
        {
            return None;
        }
        Some(largest)
    }

    fn iter_key(
        &self,
        expr: &'tcx Expr<'tcx>,
        field: Item,
        fuel: u8,
    ) -> Option<u64> {
        let remaining = fuel.checked_sub(1)?;
        if !self.is_written(expr.span) {
            return None;
        }
        if matches!(field, Item::Value)
            && let Some(largest) = self.range(expr)
        {
            return Some(largest);
        }
        let (call, name) = self.iterator(expr)?;
        let input = call.receiver?;
        if matches!((name.as_str(), call.args), ("skip" | "take", [_])) {
            return self.iter_key(input, field, remaining);
        }
        match (field, name.as_str(), call.args) {
            (Item::First, "enumerate", []) => self.enumerated_key(input),
            (Item::First, "zip", [right])
                if self.native_width(right).is_some()
                    || self.range(right).is_some() =>
            {
                self.iter_key(input, Item::Value, remaining)
            }
            _ => None,
        }
    }

    fn enumerated_key(&self, expr: &'tcx Expr<'tcx>) -> Option<u64> {
        if !self.is_written(expr.span) {
            return None;
        }
        let call = Call::resolved(self.checked, expr)?;
        if !self.is_array_method(&call, "iter") || !call.args.is_empty() {
            return None;
        }
        self.native_width(call.receiver?)?.checked_sub(1)
    }

    fn found_key(&self, expr: &'tcx Expr<'tcx>, field: Item) -> Option<u64> {
        if !self.is_written(expr.span) {
            return None;
        }
        let (call, name) = self.iterator(expr)?;
        if name.as_str() != "find" || call.args.len() != 1 {
            return None;
        }
        self.iter_key(call.receiver?, field, 12)
    }

    fn unwrapped_key(
        &self,
        expr: &'tcx Expr<'tcx>,
        field: Item,
    ) -> Option<u64> {
        if !self.is_written(expr.span) {
            return None;
        }
        let call = Call::resolved(self.checked, expr)?;
        if !self.is_core(&call)
            || !matches!(
                (self.tcx.item_name(call.def).as_str(), call.args),
                ("unwrap", []) | ("expect", [_])
            )
            || !call.inherent(
                self.tcx,
                sym::Option,
                self.tcx.item_name(call.def),
            )
        {
            return None;
        }
        self.found_key(call.receiver?, field)
    }

    fn item_pattern(&self, id: HirId, pattern: &Pat<'_>) -> Option<Item> {
        if self.is_immutable(pattern, id) {
            return Some(Item::Value);
        }
        if self.is_first_field(pattern, id) {
            return Some(Item::First);
        }
        None
    }

    fn searched_binding(&self, id: HirId) -> Option<u64> {
        let (_, Node::LetStmt(local)) = self
            .tcx
            .hir_parent_iter(id)
            .find(|(_, node)| !matches!(node, Node::Pat(_)))?
        else {
            return None;
        };
        let input = local.init?;
        if local.els.is_some() {
            return self.some_key(id, local.pat, input);
        }
        self.unwrapped_key(input, self.item_pattern(id, local.pat)?)
    }

    fn some_key(
        &self,
        id: HirId,
        pattern: &Pat<'_>,
        expr: &'tcx Expr<'tcx>,
    ) -> Option<u64> {
        let PatKind::TupleStruct(ref path, [inside], rest) = pattern.kind
        else {
            return None;
        };
        let Res::Def(DefKind::Ctor(..), constructor) =
            self.checked.qpath_res(path, pattern.hir_id)
        else {
            return None;
        };
        if rest.as_opt_usize().is_some()
            || self.tcx.opt_parent(constructor)
                != self.tcx.lang_items().option_some_variant()
        {
            return None;
        }
        self.found_key(expr, self.item_pattern(id, inside)?)
    }

    fn callback_key(&self, id: HirId) -> Option<Ordinal> {
        if self.tcx.def_kind(self.owner) != DefKind::Closure {
            return None;
        }
        let [parameter] = self.tcx.hir_body_owned_by(self.owner).params else {
            return None;
        };
        let Node::Expr(closure) = self.tcx.hir_node_by_def_id(self.owner)
        else {
            return None;
        };
        let (_, Node::Expr(parent)) =
            self.tcx.hir_parent_iter(closure.hir_id).next()?
        else {
            return None;
        };
        if !self.is_written(parent.span) {
            return None;
        }
        let outside =
            self.enclosing(self.tcx.hir_enclosing_body_owner(parent.hir_id));
        let call = Call::resolved(outside.checked, parent)?;
        let (Some(input), [argument]) = (call.receiver, call.args) else {
            return None;
        };
        if argument.hir_id != closure.hir_id {
            return None;
        }
        if self.is_immutable(parameter.pat, id)
            && outside.is_array_method(&call, "map")
        {
            return outside.constant_keys(input, 12).map(Ordinal::Map);
        }
        let PatKind::Ref(inner, _, rustc_hir::Mutability::Not) =
            parameter.pat.kind
        else {
            return None;
        };
        outside
            .found_key(parent, self.item_pattern(id, inner)?)
            .map(Ordinal::Search)
    }

    fn loop_key(&self, id: HirId) -> Option<u64> {
        let mut parents = self.tcx.hir_parent_iter(id).map(|(_, node)| node);
        let Node::PatField(field) = parents.next()? else {
            return None;
        };
        if !self.is_immutable(field.pat, id) {
            return None;
        }
        let Node::Pat(pattern) = parents.next()? else {
            return None;
        };
        let PatKind::Struct(ref path, [some], None) = pattern.kind else {
            return None;
        };
        let Res::Def(DefKind::Variant, variant) =
            self.checked.qpath_res(path, pattern.hir_id)
        else {
            return None;
        };
        if some.hir_id != field.hir_id
            || Some(variant) != self.tcx.lang_items().option_some_variant()
        {
            return None;
        }
        let Node::Arm(arm) = parents.next()? else {
            return None;
        };
        let Node::Expr(next) = parents.next()? else {
            return None;
        };
        let ExprKind::Match(call, _, MatchSource::ForLoopDesugar) = next.kind
        else {
            return None;
        };
        if arm.pat.hir_id != pattern.hir_id
            || self.iterator(call)?.1 != sym::next
        {
            return None;
        }
        let loop_expr = parents.find_map(parent_expr).filter(|expr| {
            matches!(expr.kind, ExprKind::Loop(_, _, LoopSource::ForLoop, _))
        })?;
        let Node::Arm(binding) = parents.next()? else {
            return None;
        };
        let Node::Expr(outer) = parents.next()? else {
            return None;
        };
        if binding.body.hir_id != loop_expr.hir_id {
            return None;
        }
        self.loop_input(outer).and_then(|input| self.range(input))
    }

    fn loop_input(&self, outer: &Expr<'tcx>) -> Option<&'tcx Expr<'tcx>> {
        let ExprKind::Match(call, [_], MatchSource::ForLoopDesugar) =
            outer.kind
        else {
            return None;
        };
        let called = Call::resolved(self.checked, call)?;
        let [input] = called.args else { return None };
        if Some(called.def) == self.tcx.lang_items().into_iter_fn() {
            Some(input)
        } else {
            None
        }
    }

    fn ordinal(&self, expr: &'tcx Expr<'tcx>) -> Option<Ordinal> {
        if !is_usize(self.checked.expr_ty(expr)) || !self.is_written(expr.span)
        {
            return None;
        }
        if let Some(Res::Local(id)) = self.resolution(expr) {
            return self
                .searched_binding(id)
                .map(Ordinal::Search)
                .or_else(|| self.callback_key(id))
                .or_else(|| self.loop_key(id).map(Ordinal::Loop));
        }
        self.unwrapped_key(expr, Item::Value).map(Ordinal::Search)
    }

    fn has_mut_borrow(&self, expr: &Expr<'_>) -> bool {
        self.checked.expr_adjustments(expr).iter().any(|adjust| {
            matches!(
                adjust.kind,
                adjustment::Adjust::Borrow(adjustment::AutoBorrow::Ref(
                    adjustment::AutoBorrowMutability::Mut { .. }
                ))
            )
        })
    }

    fn is_read_only(&self, expr: &Expr<'_>) -> bool {
        if self.has_mut_borrow(expr) {
            return false;
        }
        let parents =
            self.tcx.hir_parent_iter(expr.hir_id).map(|(_, node)| node);
        self.read_place(expr.hir_id, parents)
    }

    fn read_place(
        &self,
        place: HirId,
        mut parents: impl Iterator<Item = Node<'tcx>>,
    ) -> bool {
        let Some(parent) = parents.next() else {
            return true;
        };
        if let Node::Expr(expr) = parent {
            return match self.parent_use(expr, place) {
                PlaceUse::Read => true,
                PlaceUse::Write => false,
                PlaceUse::Projection(id) => self.read_place(id, parents),
            };
        }
        if let Node::LetStmt(local) = parent {
            return !pattern_borrows_mut(local.pat);
        }
        true
    }

    fn parent_use(&self, parent: &Expr<'_>, place: HirId) -> PlaceUse {
        let usage = place_use(parent, place);
        if matches!(usage, PlaceUse::Projection(_))
            && self.has_mut_borrow(parent)
        {
            return PlaceUse::Write;
        }
        usage
    }

    fn bound(
        &self,
        expr: &Expr<'tcx>,
        array: &'tcx Expr<'tcx>,
        key: &'tcx Expr<'tcx>,
    ) -> Option<Witness> {
        let width = self.native_width(array)?;
        if self.checked.type_dependent_def_id(expr.hir_id).is_none() {
            return self.scalar_access(key, width);
        }
        let ExprKind::Struct(_, [end], rustc_hir::StructTailExpr::None) =
            key.kind
        else {
            return None;
        };
        let ty::Adt(range, args) = self.checked.expr_ty(key).kind() else {
            return None;
        };
        let implementation = self.checked.type_dependent_def_id(expr.hir_id)?;
        let environment = ty::TypingEnv::post_analysis_no_rigid_aliases(
            self.tcx,
            self.owner.to_def_id(),
        );
        let dispatch = ty::Instance::try_resolve(
            self.tcx,
            environment,
            implementation,
            self.checked.node_args(expr.hir_id),
        )
        .ok()
        .flatten()?;
        let language = self.tcx.lang_items();
        if language.range_to_struct() != Some(range.did())
            || !is_usize(args.type_at(0))
            || !self.is_written(key.span)
            || end.ident.name != sym::end
            || self.tcx.trait_of_assoc(implementation) != language.index_trait()
            || dispatch.def_id().krate != language.iterator_trait()?.krate
        {
            return None;
        }
        let ordinal = self.ordinal(end.expr)?;
        if matches!(ordinal, Ordinal::Loop(largest) if largest <= width) {
            Some(Witness {
                ordinal,
                width,
                access: Access::Prefix,
            })
        } else {
            None
        }
    }

    fn scalar_access(
        &self,
        key: &'tcx Expr<'tcx>,
        width: u64,
    ) -> Option<Witness> {
        let ordinal = self.ordinal(key)?;
        if ordinal.largest() < width {
            Some(Witness {
                ordinal,
                width,
                access: Access::Scalar,
            })
        } else {
            None
        }
    }
}

pub(crate) fn proven<'tcx>(
    body: &Body<'_, 'tcx>,
    expr: &Expr<'tcx>,
    array: &'tcx Expr<'tcx>,
    key: &'tcx Expr<'tcx>,
) -> Option<Witness> {
    let origin = Origin {
        tcx: body.analysis.tcx,
        owner: body.owner,
        checked: body.checked,
        source: expr.span,
    };
    if expr.span.from_expansion() || !origin.is_read_only(expr) {
        return None;
    }
    origin.bound(expr, array, key)
}
