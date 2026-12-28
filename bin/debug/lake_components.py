"""Pass-local drainage measurements for profile_step_scaling.py --components.

Run only in a dedicated profiler process. Keep the model's original calls and
accounting order. Retain counts and cost distributions, never world objects.
"""
from collections import Counter, defaultdict
from heapq import heapreplace
from time import perf_counter_ns

import numpy as np


def components(edges):
    """Label a functional graph by terminal body or cycle, including isolated bodies."""
    labels, cycles = {}, {}
    for start in edges:
        if start in labels:
            continue
        path = {}
        node = start
        while node not in labels and node not in path:
            path[node] = len(path)
            target = edges[node]
            if target is None:
                break
            node = target
        if edges[node] is not None and node in path:
            cycles[node] = len(path) - path[node]
        root = labels.get(node, node)
        labels.update(dict.fromkeys(path, root))
    return labels, cycles


def makespan(descending, workers):
    """Optimistic offline list schedule. Each pass ends with a barrier."""
    loads = [0] * workers
    for duration in descending:
        heapreplace(loads, loads[0] + duration)
    return max(loads)


def quantiles(values):
    return dict(zip(("p50", "p90", "p99", "max"), map(float, np.percentile(values, [50, 90, 99, 100]))))


class LakeComponents:
    def __init__(self):
        self.counts = Counter()
        self.histogram = defaultdict(Counter)
        self.schedule = Counter()
        self.widths = []
        self.durations = []
        self.largest_shares = []
        self.in_body = False

    def install(self):
        from app.hydroclimate import lakes
        self.order = lakes._ordered_spill_bodies
        self.advance = lakes._advance_prognostic_body
        self.transfer = lakes._trace_transfer
        self.transitions = lakes._record_body_transitions
        self.settle = lakes._settle_prognostic_slice
        self.integrate = lakes._integrate_body_volume
        self.release = lakes._release_broken_cycles
        self.reroute = lakes._reroute_final_surplus
        lakes._ordered_spill_bodies = self.start_pass
        lakes._advance_prognostic_body = self.time_body
        lakes._trace_transfer = self.record_transfer
        lakes._record_body_transitions = self.finish_pass
        lakes._settle_prognostic_slice = self.slice
        lakes._integrate_body_volume = self.time_integrate
        lakes._release_broken_cycles = self.record_release
        lakes._reroute_final_surplus = self.record_reroute

    def slice(self, *args, **kwargs):
        self.counts["slices"] += 1
        self.accounting = args[10]
        self.pass_index = 0
        result = self.settle(*args, **kwargs)
        self.counts["max_passes_per_slice"] = max(self.counts["max_passes_per_slice"], self.pass_index)
        return result

    def start_pass(self, bodies, leaf_of_node, owners, by_id, n):
        ordered = self.order(bodies, leaf_of_node, owners, by_id, n)
        self.pass_index += 1
        self.counts["passes"] += 1
        self.counts["active"] += len(ordered)
        self.cost = {}
        self.real_chain = Counter()
        positions = {id(body): i for i, body in enumerate(ordered)}
        edges = {}
        for body in ordered:
            target = body.outlet_target_idx
            receiver = owners.get(int(leaf_of_node[target])) if 0 <= target < n else None
            edges[id(body)] = id(receiver) if receiver is not None and receiver is not body else None
        self.labels, self.cycles = components(edges)
        self.counts["cycles"] += len(self.cycles)
        self.counts["cycle_nodes"] += sum(self.cycles.values())
        self.counts["longest_cycle"] = max(self.counts["longest_cycle"], max(self.cycles.values(), default=0))
        chains = Counter()
        for source, target in edges.items():
            if target is not None and positions[source] < positions[target]:
                chains[target] = max(chains[target], chains[source] + 1)
        self.counts["longest_forward"] = max(self.counts["longest_forward"], max(chains.values(), default=0))
        return ordered

    def record_transfer(self, accounting, source, receiver, target, volume, *, internal, depth):
        if internal:
            self.counts["internal_hops"] += 1
            if self.in_body:
                self.last_receiver = id(receiver)
                self.hops += 1
        else:
            self.last_receiver = None
        return self.transfer(accounting, source, receiver, target, volume, internal=internal, depth=depth)

    def time_body(self, body, *args):
        self.in_body = True
        self.last_receiver = None
        self.hops = 0
        started = perf_counter_ns()
        result = self.advance(body, *args)
        duration = perf_counter_ns() - started
        self.in_body = False
        self.cost[id(body)] = duration
        self.counts["member_visits"] += len(body.members)
        self.counts["advances"] += 1
        if self.pass_index > 1:
            self.counts["flush_advances"] += 1
        pending, processed = args[-2:]
        receiver = self.last_receiver
        if receiver in pending and receiver not in processed:
            self.counts["forward_deliveries"] += 1
            self.real_chain[receiver] = max(self.real_chain[receiver], self.real_chain[id(body)] + 1)
        self.counts["max_hops_in_call"] = max(self.counts["max_hops_in_call"], self.hops)
        return result

    def time_integrate(self, *args):
        started = perf_counter_ns()
        result = self.integrate(*args)
        self.counts["integrate_ns"] += perf_counter_ns() - started
        self.counts["integrations"] += 1
        return result

    def record_release(self, accounting, active_bodies):
        before = len(accounting.cycle_surplus)
        result = self.release(accounting, active_bodies)
        self.counts["released_leaves"] += before - len(accounting.cycle_surplus)
        return result

    def record_reroute(self, *args, **kwargs):
        self.counts["held_for_rerouting"] += len(self.accounting.cycle_surplus)
        result = self.reroute(*args, **kwargs)
        self.counts["deferred_owner_leaves"] += len(self.accounting.deferred)
        return result

    def finish_pass(self, before, after, *args):
        self.counts["deferred_leaves"] += len(self.accounting.deferred)
        self.counts["longest_delivery"] = max(self.counts["longest_delivery"], max(self.real_chain.values(), default=0))
        old, new = set(map(id, before)), set(map(id, after))
        if old != new:
            self.counts["changed_passes"] += 1
            self.counts["parent_entries"] += sum(1 for b in after if b.children and id(b) not in old)
            self.counts["parent_exits"] += sum(1 for b in before if b.children and id(b) not in new)
        self.measure_load()
        return self.transitions(before, after, *args)

    def measure_load(self):
        sizes = Counter(self.labels.values())
        costs = Counter()
        for node, duration in self.cost.items():
            costs[self.labels[node]] += duration
        for root, size in sizes.items():
            bucket = next((str(k) for k in (1, 2, 4, 8, 16, 32) if size <= k), "larger")
            row = self.histogram[bucket]
            row["components"] += 1
            row["bodies"] += size
            row["ns"] += costs[root]
            if root in self.cycles:
                self.counts["cyclic_component_ns"] += costs[root]
        durations = sorted(costs.values(), reverse=True)
        self.widths.append(len(durations))
        if durations:
            self.largest_shares.append(durations[0] / sum(durations))
            self.durations.extend(durations)
            self.counts["critical_ns"] += durations[0]
            self.counts["active_passes"] += 1
            for workers in (1, 2, 4, 8):
                self.schedule[workers] += makespan(durations, workers)

    def report(self):
        return dict(counts=self.counts, by_size_upper_bound=self.histogram,
                    scheduled_ns=self.schedule, working_components=quantiles(self.widths),
                    component_ns=quantiles(self.durations), largest_share=quantiles(self.largest_shares))
