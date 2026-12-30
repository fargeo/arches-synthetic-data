import { describe, expect, it } from "vitest";

import {
    estimateTotals,
    tilesPerResource,
} from "@/arches_synthetic_data/MockDataManager/utils/estimate-counts.ts";

import type {
    Cardinality,
    NodegroupConfiguration,
    ResourceModelConfiguration,
} from "@/arches_synthetic_data/MockDataManager/types.ts";

function nodegroup(
    nodegroupid: string,
    tileCount: number,
    cardinality: Cardinality = "n",
    parentNodegroupId: string | null = null,
): NodegroupConfiguration {
    return {
        nodegroupid,
        name: nodegroupid,
        parent_nodegroupid: parentNodegroupId,
        cardinality,
        depth: parentNodegroupId ? 1 : 0,
        tile_count: tileCount,
        nodes: [],
    };
}

function resourceModel(
    resourceCount: number,
    nodegroups: NodegroupConfiguration[],
): ResourceModelConfiguration {
    return {
        graphid: "graph",
        name: "Model",
        slug: "model",
        is_active: true,
        resource_count: resourceCount,
        nodegroups,
    };
}

describe("tilesPerResource", () => {
    it("counts one tile per nodegroup by default", () => {
        const model = resourceModel(1, [
            nodegroup("names", 1),
            nodegroup("dates", 1),
        ]);
        expect(tilesPerResource(model)).toBe(2);
    });

    it("multiplies nested tiles by their parent tiles", () => {
        const model = resourceModel(1, [
            nodegroup("parent", 3),
            nodegroup("child", 2, "n", "parent"),
        ]);
        expect(tilesPerResource(model)).toBe(3 + 6);
    });

    it("caps cardinality-one nodegroups at one tile", () => {
        const model = resourceModel(1, [nodegroup("single", 4, "1")]);
        expect(tilesPerResource(model)).toBe(1);
    });

    it("skips children of a nodegroup with no tiles", () => {
        const model = resourceModel(1, [
            nodegroup("parent", 0),
            nodegroup("child", 5, "n", "parent"),
        ]);
        expect(tilesPerResource(model)).toBe(0);
    });
});

describe("estimateTotals", () => {
    it("sums resources and tiles across models", () => {
        const totals = estimateTotals([
            resourceModel(2, [nodegroup("names", 3)]),
            resourceModel(4, [nodegroup("dates", 1)]),
        ]);
        expect(totals).toEqual({ resources: 6, tiles: 2 * 3 + 4 * 1 });
    });
});
