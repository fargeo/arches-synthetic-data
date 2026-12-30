<script setup lang="ts">
import { useGettext } from "vue3-gettext";

import Column from "openvue/column";
import DataTable from "openvue/datatable";
import InputNumber from "openvue/inputnumber";
import Tag from "openvue/tag";

import type { NodegroupConfiguration } from "@/arches_synthetic_data/MockDataManager/types.ts";

const TILE_COUNT_CHANGED_EVENT = "tile-count-changed" as const;
const INDENT_REM_PER_LEVEL = 1.5;
const SINGLE_TILE_CARDINALITY = "1";

export interface TileCountChangedEvent {
    nodegroupId: string;
    tileCount: number;
}

const props = defineProps<{
    nodegroups: NodegroupConfiguration[];
    maxTileCount: number;
}>();

const emit = defineEmits<{
    (
        event: typeof TILE_COUNT_CHANGED_EVENT,
        payload: TileCountChangedEvent,
    ): void;
}>();

const { $gettext } = useGettext();

function maximumFor(nodegroup: NodegroupConfiguration): number {
    return nodegroup.cardinality === SINGLE_TILE_CARDINALITY
        ? 1
        : props.maxTileCount;
}

function indentFor(nodegroup: NodegroupConfiguration): Record<string, string> {
    return {
        paddingInlineStart: `${nodegroup.depth * INDENT_REM_PER_LEVEL}rem`,
    };
}

function nodeSummary(nodegroup: NodegroupConfiguration): string {
    return nodegroup.nodes
        .map((node) => `${node.alias || node.name} (${node.datatype})`)
        .join(", ");
}

function onTileCountChanged(
    nodegroup: NodegroupConfiguration,
    value: number | null,
): void {
    emit(TILE_COUNT_CHANGED_EVENT, {
        nodegroupId: nodegroup.nodegroupid,
        tileCount: value ?? 0,
    });
}
</script>

<template>
    <DataTable
        class="nodegroup-table"
        data-key="nodegroupid"
        size="small"
        :value="nodegroups"
    >
        <template #empty>
            <span>{{ $gettext("This model has no nodegroups.") }}</span>
        </template>
        <Column :header="$gettext('Nodegroup')">
            <template #body="{ data }">
                <div
                    class="nodegroup-name"
                    :style="indentFor(data)"
                >
                    <span
                        v-if="data.depth > 0"
                        class="nested-marker"
                        aria-hidden="true"
                    >
                        <i class="pi pi-angle-right" />
                    </span>
                    <span
                        v-tooltip.top="nodeSummary(data)"
                        class="nodegroup-label"
                    >
                        {{ data.name }}
                    </span>
                </div>
            </template>
        </Column>
        <Column :header="$gettext('Cardinality')">
            <template #body="{ data }">
                <Tag
                    severity="secondary"
                    :value="
                        data.cardinality === '1'
                            ? $gettext('One tile')
                            : $gettext('Many tiles')
                    "
                />
            </template>
        </Column>
        <Column :header="$gettext('Nodes')">
            <template #body="{ data }">
                <span>{{ data.nodes.length }}</span>
            </template>
        </Column>
        <Column :header="$gettext('Tiles')">
            <template #body="{ data }">
                <InputNumber
                    button-layout="horizontal"
                    input-class="count-input"
                    :show-buttons="true"
                    :aria-label="
                        $gettext('Tiles for %{nodegroup}', {
                            nodegroup: data.name,
                        })
                    "
                    :model-value="data.tile_count"
                    :min="0"
                    :max="maximumFor(data)"
                    @update:model-value="onTileCountChanged(data, $event)"
                />
            </template>
        </Column>
    </DataTable>
    <p class="nested-hint">
        <span>
            {{
                $gettext(
                    "Nested nodegroups get this many tiles for each parent tile.",
                )
            }}
        </span>
    </p>
</template>

<style scoped>
.nodegroup-name {
    display: flex;
    align-items: center;
    gap: 0.25rem;
}

.nested-marker {
    color: var(--p-text-muted-color);
}

.nodegroup-label {
    cursor: help;
}

.nested-hint {
    margin-block-start: 0.5rem;
    color: var(--p-text-muted-color);
    font-size: 0.875rem;
}

:deep(.count-input) {
    inline-size: 4rem;
    text-align: center;
}
</style>
