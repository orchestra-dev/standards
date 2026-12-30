use rustc_ast::LitKind;
use rustc_hir::{
    Expr, ExprKind, MatchSource, Node, PatKind, StmtKind, UnOp,
    def::{DefKind, Res},
};
use rustc_middle::ty::{self, Ty, TyCtxt};
use rustc_span::{Symbol, sym};

use crate::analysis::{Body, Call};

fn enum_key<'tcx>(tcx: TyCtxt<'tcx>, map: Ty<'tcx>, key: Ty<'tcx>) -> bool {
    let ty::Adt(container, args) = map.peel_refs().kind() else {
        return false;
    };
    let id = container.did();
    !id.is_local()
        && tcx.crate_name(id.krate).as_str() == "enum_map"
        && tcx.item_name(id).as_str() == "EnumMap"
        && args.types().next() == Some(key)
}

fn constant_index(
    body: &Body<'_, '_>,
    container: &Expr<'_>,
    key: &Expr<'_>,
) -> Option<bool> {
    let tcx = body.analysis.tcx;
    let ty::Array(_, length) = body.ty(container).peel_refs().kind() else {
        return None;
    };
    let size = length.try_to_target_usize(tcx)?;
    let index = if let ExprKind::Lit(literal) = key.kind
        && let LitKind::Int(value, _) = literal.node
    {
        u64::try_from(value.get()).ok()?
    } else if let ExprKind::Path(ref path) = key.kind
        && let Res::Def(DefKind::Const, id) =
            body.checked.qpath_res(path, key.hir_id)
    {
        tcx.const_eval_poly(id).ok()?.try_to_target_usize(tcx)?
    } else {
        return None;
    };
    Some(index < size)
}

pub(crate) fn index(body: &mut Body<'_, '_>, expr: &Expr<'_>) {
    if let ExprKind::Index(container, key, _) = expr.kind
        && !expr.span.from_expansion()
        && constant_index(body, container, key) != Some(true)
        && !enum_key(body.analysis.tcx, body.ty(container), body.ty(key))
    {
        body.record(expr.span, "construct-expr-index", "this lookup can panic. Use get for partial access or an EnumMap with a total key".into());
    }
}

fn standard(tcx: TyCtxt<'_>, call: &Call<'_>) -> bool {
    !call.def.is_local()
        && matches!(
            tcx.crate_name(call.def.krate).as_str(),
            "core" | "alloc" | "std"
        )
}

fn sides<'tcx>(
    tcx: TyCtxt<'tcx>,
    call: &Call<'tcx>,
) -> Option<[&'tcx Expr<'tcx>; 2]> {
    if !standard(tcx, call)
        || tcx.opt_item_name(call.def)?.as_str() != "zip"
        || call.inherent(tcx, sym::Option, Symbol::intern("zip"))
    {
        return None;
    }
    match (call.receiver, call.args) {
        (Some(left), [right]) | (None, [left, right]) => Some([left, right]),
        _ => None,
    }
}

fn sequence<'tcx>(
    body: &Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
) -> &'tcx Expr<'tcx> {
    let tcx = body.analysis.tcx;
    if let Some(call) = body.call(expr)
        && standard(tcx, &call)
        && matches!(
            tcx.item_name(call.def).as_str(),
            "iter" | "iter_mut" | "into_iter"
        )
        && let Some(value) = call.first()
    {
        return value.peel_borrows();
    }
    expr.peel_borrows()
}

fn length<'tcx>(
    body: &Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
) -> Option<ty::Const<'tcx>> {
    let value = sequence(body, expr);
    if let ty::Array(_, length) = body.ty(value).peel_refs().kind() {
        return Some(*length);
    }
    let call = body.call(value)?;
    let tcx = body.analysis.tcx;
    if let Some(id) = tcx.trait_of_assoc(call.def)
        && tcx.is_diagnostic_item(sym::Iterator, id)
        && matches!(
            tcx.item_name(call.def).as_str(),
            "map" | "copied" | "cloned"
        )
    {
        return length(body, call.first()?);
    }
    let [left, right] = sides(tcx, &call)?;
    let size = length(body, left)?;
    if size == length(body, right)? {
        Some(size)
    } else {
        None
    }
}

fn starts_at_zero(expr: &Expr<'_>) -> bool {
    matches!(expr.kind, ExprKind::Struct(_, [field], _) if matches!(field.expr.kind, ExprKind::Lit(literal) if matches!(literal.node, LitKind::Int(value, _) if value.get() == 0)))
}

fn slot_write<'tcx>(
    body: &Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
    left: &'tcx Expr<'tcx>,
) -> Option<()> {
    let tcx = body.analysis.tcx;
    let slots = body.call(left)?;
    if !standard(tcx, &slots) || tcx.item_name(slots.def).as_str() != "iter_mut"
    {
        return None;
    }
    let Node::Expr(input) = tcx.parent_hir_node(expr.hir_id) else {
        return None;
    };
    let Node::Expr(outer) = tcx.parent_hir_node(input.hir_id) else {
        return None;
    };
    let ExprKind::Match(_, [arm], MatchSource::ForLoopDesugar) = outer.kind
    else {
        return None;
    };
    let ExprKind::Loop(desugared, ..) = arm.body.kind else {
        return None;
    };
    let [advance] = desugared.stmts else {
        return None;
    };
    let StmtKind::Expr(next) = advance.kind else {
        return None;
    };
    let ExprKind::Match(_, [_, step], MatchSource::ForLoopDesugar) = next.kind
    else {
        return None;
    };
    let PatKind::Struct(_, [pair], _) = step.pat.kind else {
        return None;
    };
    let PatKind::Tuple([first, _], _) = pair.pat.kind else {
        return None;
    };
    let PatKind::Binding(_, slot, _, None) = first.kind else {
        return None;
    };
    let ExprKind::Block(block, _) = step.body.kind else {
        return None;
    };
    let write = match (block.stmts, block.expr) {
        ([statement], None) => match statement.kind {
            StmtKind::Semi(value) | StmtKind::Expr(value) => value,
            StmtKind::Let(_) | StmtKind::Item(_) => return None,
        },
        ([], Some(value)) => value,
        _ => return None,
    };
    let (ExprKind::Assign(place, _, _) | ExprKind::AssignOp(_, place, _)) =
        write.kind
    else {
        return None;
    };
    let ExprKind::Unary(UnOp::Deref, binding) = place.kind else {
        return None;
    };
    if body.immutable_local(binding) == Some(slot) {
        Some(())
    } else {
        None
    }
}

fn same_place<'tcx>(
    body: &Body<'_, 'tcx>,
    left: &'tcx Expr<'tcx>,
    right: &'tcx Expr<'tcx>,
) -> bool {
    let a = left.peel_borrows();
    let b = right.peel_borrows();
    if let (ExprKind::Field(x, f), ExprKind::Field(y, g)) = (a.kind, b.kind) {
        return f.name == g.name && same_place(body, x, y);
    }
    !matches!(body.ty(a).kind(), ty::Ref(_, _, rustc_hir::Mutability::Mut))
        && body
            .immutable_local(a)
            .is_some_and(|id| body.immutable_local(b) == Some(id))
}

fn length_of<'tcx>(
    body: &Body<'_, 'tcx>,
    value: &'tcx Expr<'tcx>,
) -> Option<&'tcx Expr<'tcx>> {
    let tcx = body.analysis.tcx;
    let call = body.call(value.peel_borrows())?;
    let source = call.receiver?;
    let ty = body.ty(source).peel_refs();
    if standard(tcx, &call)
        && tcx.item_name(call.def) == sym::len
        && (matches!(ty.kind(), ty::Array(..) | ty::Slice(_))
            || matches!(ty.kind(), ty::Adt(adt, _) if tcx.is_diagnostic_item(sym::Vec, adt.did())))
    {
        Some(source)
    } else {
        None
    }
}

fn asserted_lengths<'tcx>(
    body: &Body<'_, 'tcx>,
    statement: &'tcx rustc_hir::Stmt<'tcx>,
) -> Option<[&'tcx Expr<'tcx>; 2]> {
    let (StmtKind::Expr(value) | StmtKind::Semi(value)) = statement.kind else {
        return None;
    };
    let check = value.peel_drop_temps().peel_blocks();
    let def = check.span.ctxt().outer_expn_data().macro_def_id?;
    if !body
        .analysis
        .tcx
        .is_diagnostic_item(Symbol::intern("assert_eq_macro"), def)
    {
        return None;
    }
    let ExprKind::Match(subject, ..) = check.kind else {
        return None;
    };
    let ExprKind::Tup([a, b]) = subject.kind else {
        return None;
    };
    Some([length_of(body, a)?, length_of(body, b)?])
}

fn checked_pair<'tcx>(
    body: &Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
    left: &'tcx Expr<'tcx>,
    right: &'tcx Expr<'tcx>,
) -> bool {
    let compares = |[x, y]: [&'tcx Expr<'tcx>; 2]| {
        (same_place(body, left, x) && same_place(body, right, y))
            || (same_place(body, left, y) && same_place(body, right, x))
    };
    let mut child = expr.hir_id;
    for (id, node) in body.analysis.tcx.hir_parent_iter(child) {
        if let Node::Expr(parent) = node
            && let ExprKind::If(condition, yes, _) = parent.kind
            && yes.hir_id == child
            && let ExprKind::Binary(op, a, b) = condition.peel_drop_temps().kind
            && op.node == rustc_hir::BinOpKind::Eq
            && let (Some(x), Some(y)) = (length_of(body, a), length_of(body, b))
            && compares([x, y])
        {
            return true;
        }
        if let Node::Block(block) = node
            && let before = block
                .stmts
                .iter()
                .position(|stmt| stmt.hir_id == child)
                .unwrap_or(block.stmts.len())
            && before > 0
        {
            return block.stmts[..before]
                .iter()
                .rev()
                .map_while(|stmt| asserted_lengths(body, stmt))
                .any(compares);
        }
        if matches!(
            node,
            Node::Item(_)
                | Node::ImplItem(_)
                | Node::Expr(Expr {
                    kind: ExprKind::Loop(..) | ExprKind::Closure(..),
                    ..
                })
        ) {
            break;
        }
        child = id;
    }
    false
}

fn successful_value<'tcx>(
    body: &Body<'_, 'tcx>,
    value: &'tcx Expr<'tcx>,
) -> &'tcx Expr<'tcx> {
    let current = body.initialized(value);
    if let ExprKind::Match(branch, _, MatchSource::TryDesugar(_)) = current.kind
        && let ExprKind::Call(_, [operand]) = branch.kind
    {
        successful_value(body, operand)
    } else if let Some(call) = body.call(current)
        && standard(body.analysis.tcx, &call)
        && matches!(
            body.analysis.tcx.item_name(call.def).as_str(),
            "ok_or" | "ok_or_else" | "expect" | "unwrap"
        )
        && let Some(source) = call.receiver
    {
        successful_value(body, source)
    } else if let Some(call) = body.call(current)
        && call.inherent(
            body.analysis.tcx,
            sym::Option,
            Symbol::intern("and_then"),
        )
        && let [argument] = call.args
        && let ExprKind::Closure(closure) = argument.kind
    {
        crate::enums::grouped(body.analysis.tcx.hir_body(closure.body).value)
    } else {
        current
    }
}

fn prefix_count<'tcx>(
    body: &Body<'_, 'tcx>,
    input: &'tcx Expr<'tcx>,
) -> Option<&'tcx Expr<'tcx>> {
    let tcx = body.analysis.tcx;
    let mut source = input;
    let mut width = None;
    if let Some(id) = body.immutable_local(input)
        && let Node::Pat(tuple) = tcx.parent_hir_node(id)
        && let PatKind::Tuple([first, _], _) = tuple.kind
        && first.hir_id == id
        && let Node::LetStmt(local) = tcx.parent_hir_node(tuple.hir_id)
        && let Some(split) = body.call(local.init?)
        && standard(tcx, &split)
        && tcx.item_name(split.def).as_str() == "as_chunks"
        && let ty::Slice(item) = body.ty(input).peel_refs().kind()
        && let ty::Array(_, size) = item.kind()
    {
        width = Some(size.try_to_target_usize(tcx)?);
        source = split.receiver?;
    }
    let get = body.call(successful_value(body, source))?;
    if !standard(tcx, &get) || tcx.item_name(get.def).as_str() != "get" {
        return None;
    }
    let [argument] = get.args else { return None };
    let original = if let Some(clone) = body.call(argument)
        && standard(tcx, &clone)
        && tcx.item_name(clone.def) == sym::clone
    {
        clone.receiver?
    } else {
        argument
    };
    let range = body.initialized(original);
    let ty::Adt(adt, _) = body.ty(range).kind() else {
        return None;
    };
    let ExprKind::Struct(_, fields, _) = range.kind else {
        return None;
    };
    let end = if let [end] = fields
        && Some(adt.did()) == tcx.lang_items().range_to_struct()
    {
        end.expr
    } else if let [start, end] = fields
        && Some(adt.did()) == tcx.lang_items().range_struct()
        && let Some(add) = body.call(successful_value(body, end.expr))
        && standard(tcx, &add)
        && tcx.item_name(add.def).as_str() == "checked_add"
        && same_place(body, start.expr, add.receiver?)
    {
        add.args.first()?
    } else {
        return None;
    };
    let Some(size) = width else { return Some(end) };
    let multiply = body.call(successful_value(body, end))?;
    let [factor] = multiply.args else { return None };
    if standard(tcx, &multiply)
        && matches!(
            tcx.item_name(multiply.def).as_str(),
            "checked_mul" | "saturating_mul"
        )
        && let ExprKind::Lit(literal) = factor.kind
        && let LitKind::Int(value, _) = literal.node
        && value.get() == u128::from(size)
    {
        return multiply.receiver;
    }
    None
}

fn aligned<'tcx>(
    body: &Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
    mut a: &'tcx Expr<'tcx>,
    b: &'tcx Expr<'tcx>,
) -> bool {
    while let Some(call) = body.call(a)
        && let Some([first, _]) = sides(body.analysis.tcx, &call)
    {
        a = first;
    }
    let left = sequence(body, a);
    let right = sequence(body, b);
    if checked_pair(body, expr, left, right) {
        return true;
    }
    let left_count = prefix_count(body, left);
    let right_count = prefix_count(body, right);
    let counted = |count, other| {
        length_of(body, count)
            .is_some_and(|source| same_place(body, source, other))
    };
    if left_count.is_some_and(|n| counted(n, right))
        || right_count.is_some_and(|n| counted(n, left))
    {
        return true;
    }
    let (Some(first), Some(second)) = (left_count, right_count) else {
        return false;
    };
    same_place(body, first, second)
        || length_of(body, first).is_some_and(|source| counted(second, source))
}

fn bounded_read<'tcx>(
    body: &Body<'_, 'tcx>,
    input: &'tcx Expr<'tcx>,
    other: &'tcx Expr<'tcx>,
) -> Option<()> {
    let tcx = body.analysis.tcx;
    let mut source = body.initialized(input);
    if let ty::Ref(_, inner, rustc_hir::Mutability::Mut) =
        body.ty(source).kind()
        && let ty::Adt(adt, _) = inner.kind()
        && tcx.is_diagnostic_item(Symbol::intern("SliceIter"), adt.did())
    {
        return Some(());
    }
    let mut call = body.call(source)?;
    while let Some(method) = crate::analysis::iterator(body, &call) {
        source = match method.as_str() {
            "chain" => call.args.first()?,
            "collect" | "copied" | "cloned" => call.receiver?,
            "take" => break,
            _ => return None,
        };
        call = body.call(source)?;
    }
    if matches!(
        tcx.get_diagnostic_name(call.def)
            .as_ref()
            .map(Symbol::as_str),
        Some("iter_repeat" | "iter_repeat_with")
    ) || crate::analysis::iterator(body, &call)
        == Some(Symbol::intern("take"))
        && same_place(
            body,
            length_of(body, call.args.first()?)?,
            sequence(body, other),
        )
    {
        Some(())
    } else {
        None
    }
}

fn consumer<'tcx>(
    body: &Body<'_, 'tcx>,
    value: &'tcx Expr<'tcx>,
) -> Option<(&'tcx Expr<'tcx>, Symbol, &'tcx [Expr<'tcx>])> {
    let Node::Expr(next) = body.analysis.tcx.parent_hir_node(value.hir_id)
    else {
        return None;
    };
    let call = body.call(next)?;
    let method = crate::analysis::iterator(body, &call)?;
    if call.receiver?.hir_id == value.hir_id {
        Some((next, method, call.args))
    } else {
        None
    }
}

struct Reads(Vec<rustc_hir::HirId>);

impl<'v> rustc_hir::intravisit::Visitor<'v> for Reads {
    fn visit_expr(&mut self, expr: &'v Expr<'v>) {
        if let ExprKind::Path(rustc_hir::QPath::Resolved(_, path)) = expr.kind
            && let Res::Local(id) = path.res
        {
            self.0.push(id);
        }
        rustc_hir::intravisit::walk_expr(self, expr);
    }
}

fn comparison<'tcx>(
    body: &Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
) -> Option<()> {
    let tcx = body.analysis.tcx;
    let (next, operation, inputs) = consumer(body, expr)?;
    let numbered = operation.as_str() == "enumerate";
    let (_, method, args) = if numbered {
        consumer(body, next)?
    } else {
        (next, operation, inputs)
    };
    if !matches!(method.as_str(), "all" | "any" | "position" | "rposition") {
        return None;
    }
    let ExprKind::Closure(closure) = args.first()?.kind else {
        return None;
    };
    let callback = tcx.hir_body(closure.body);
    let pat = callback.params.first()?.pat;
    let pair = if !numbered {
        pat
    } else if let PatKind::Tuple([_, nested], _) = pat.kind {
        nested
    } else {
        return None;
    };
    let PatKind::Tuple([first, second], _) = pair.kind else {
        return None;
    };
    let mut reads = Reads(Vec::new());
    rustc_hir::intravisit::Visitor::visit_expr(&mut reads, callback.value);
    if [first, second].iter().all(|part| {
        let mut used = false;
        part.each_binding(|_, id, _, _| used |= reads.0.contains(&id));
        used
    }) {
        Some(())
    } else {
        None
    }
}

pub(crate) fn pairing<'tcx>(
    body: &mut Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
    call: &Call<'tcx>,
) {
    if expr.span.from_expansion() {
        return;
    }
    let Some([left, right]) = sides(body.analysis.tcx, call) else {
        return;
    };
    if length(body, expr).is_some() {
        return;
    }
    let tcx = body.analysis.tcx;
    for (counter, values) in [(left, right), (right, left)] {
        if let Some(limit) =
            crate::admission::narrow_counter(tcx, body.ty(counter))
            && let source = body.ty(sequence(body, values)).peel_refs()
            && (matches!(source.kind(), ty::Slice(_) | ty::Array(..))
                || matches!(source.kind(), ty::Adt(adt,_) if tcx.is_diagnostic_item(sym::Vec, adt.did())))
            && !matches!(length(body, values).and_then(|size| size.try_to_target_usize(tcx)), Some(size) if size < limit && starts_at_zero(counter))
        {
            body.record(expr.span, "narrow-zip-counter", "An open-ended counter can overflow before zip stops. Enumerate the sequence and check each index conversion".into());
        }
    }
    if slot_write(body, expr, left).is_some()
        || aligned(body, expr, left, right)
        || bounded_read(body, left, right).is_some()
        || bounded_read(body, right, left).is_some()
        || comparison(body, expr).is_some()
    {
        return;
    }
    for counter in [left, right] {
        let ty::Adt(range, args) = body.ty(counter).kind() else {
            continue;
        };
        let items = tcx.lang_items();
        if [
            items.range_from_struct(),
            items.range_struct(),
            items.range_inclusive_struct(),
        ]
        .contains(&Some(range.did()))
            && args.type_at(0).is_integral()
            && matches!(counter.kind, ExprKind::Struct(..) | ExprKind::Call(..))
        {
            return;
        }
    }
    body.record(expr.span, "zip-pairs-by-position", "zip stops at the shorter input. Check both lengths before pairing, take matching slices or store related values together".into());
}
