export type Cardinality = "1" | "n";

export interface MockDataNode {
    alias: string;
    name: string;
    datatype: string;
}

export interface NodegroupConfiguration {
    nodegroupid: string;
    name: string;
    parent_nodegroupid: string | null;
    cardinality: Cardinality;
    depth: number;
    tile_count: number;
    nodes: MockDataNode[];
}

export interface ResourceModelConfiguration {
    graphid: string;
    name: string;
    slug: string;
    is_active: boolean;
    resource_count: number;
    nodegroups: NodegroupConfiguration[];
}

export interface MockDataLimits {
    max_resource_count: number;
    max_tile_count: number;
}

export interface MockDataConfiguration {
    format: string;
    version: number;
    limits: MockDataLimits;
    resource_models: ResourceModelConfiguration[];
}

export interface ImportSummary {
    transaction_id: string;
    resources_created: number;
    tiles_created: number;
    resources_skipped: number;
    warnings: string[];
}

export interface ApiErrorBody {
    title?: string;
    message?: string | string[];
}
