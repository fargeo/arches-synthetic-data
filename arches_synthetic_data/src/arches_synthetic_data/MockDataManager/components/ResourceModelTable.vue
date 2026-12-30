<script setup lang="ts">
import { ref } from "vue";
import { useGettext } from "vue3-gettext";

import Column from "openvue/column";
import DataTable from "openvue/datatable";
import InputNumber from "openvue/inputnumber";
import Tag from "openvue/tag";

import NodegroupTable from "@/arches_synthetic_data/MockDataManager/components/NodegroupTable.vue";

import { tilesPerResource } from "@/arches_synthetic_data/MockDataManager/utils/estimate-counts.ts";

import type { TileCountChangedEvent } from "@/arches_synthetic_data/MockDataManager/components/NodegroupTable.vue";
import type {
    MockDataLimits,
    ResourceModelConfiguration,
} from "@/arches_synthetic_data/MockDataManager/types.ts";

const RESOURCE_COUNT_CHANGED_EVENT = "resource-count-changed" as const;
const TILE_COUNT_CHANGED_EVENT = "tile-count-changed" as const;

export interface ResourceCountChangedEvent {
    graphId: string;
    resourceCount: number;
}

export interface ModelTileCountChangedEvent extends TileCountChangedEvent {
    graphId: string;
}

defineProps<{
    resourceModels: ResourceModelConfiguration[];
    limits: MockDataLimits;
}>();

const emit = defineEmits<{
    (
        event: typeof RESOURCE_COUNT_CHANGED_EVENT,
        payload: ResourceCountChangedEvent,
    ): void;
    (
        event: typeof TILE_COUNT_CHANGED_EVENT,
        payload: ModelTileCountChangedEvent,
    ): void;
}>();

const { $gettext } = useGettext();

const expandedRows = ref<Record<string, boolean>>({});

function onResourceCountChanged(graphId: string, value: number | null): void {
    emit(RESOURCE_COUNT_CHANGED_EVENT, {
        graphId,
        resourceCount: value ?? 0,
    });
}

function onTileCountChanged(
    graphId: string,
    payload: TileCountChangedEvent,
): void {
    emit(TILE_COUNT_CHANGED_EVENT, { graphId, ...payload });
}
</script>

<template>
    <DataTable
        v-model:expanded-rows="expandedRows"
        class="resource-model-table"
        data-key="graphid"
        :value="resourceModels"
    >
        <template #empty>
            <span>{{
                $gettext("No published resource models were found.")
            }}</span>
        </template>
        <Column
            class="expander-column"
            :expander="true"
        />
        <Column :header="$gettext('Resource model')">
            <template #body="{ data }">
                <div class="model-name">
                    <span>{{ data.name }}</span>
                    <Tag
                        v-if="!data.is_active"
                        severity="warn"
                        :value="$gettext('Inactive')"
                    />
                </div>
            </template>
        </Column>
        <Column :header="$gettext('Nodegroups')">
            <template #body="{ data }">
                <span>{{ data.nodegroups.length }}</span>
            </template>
        </Column>
        <Column :header="$gettext('Resources')">
            <template #body="{ data }">
                <InputNumber
                    button-layout="horizontal"
                    input-class="count-input"
                    :show-buttons="true"
                    :aria-label="
                        $gettext('Resources for %{model}', {
                            model: data.name,
                        })
                    "
                    :model-value="data.resource_count"
                    :min="0"
                    :max="limits.max_resource_count"
                    @update:model-value="
                        onResourceCountChanged(data.graphid, $event)
                    "
                />
            </template>
        </Column>
        <Column :header="$gettext('Tiles per resource')">
            <template #body="{ data }">
                <span>{{ tilesPerResource(data) }}</span>
            </template>
        </Column>
        <template #expansion="{ data }">
            <div class="nodegroup-panel">
                <NodegroupTable
                    :nodegroups="data.nodegroups"
                    :max-tile-count="limits.max_tile_count"
                    @tile-count-changed="
                        onTileCountChanged(data.graphid, $event)
                    "
                />
            </div>
        </template>
    </DataTable>
</template>

<style scoped>
.model-name {
    display: flex;
    align-items: center;
    gap: 0.5rem;
    font-weight: 600;
}

.expander-column {
    inline-size: 3rem;
}

.nodegroup-panel {
    padding-block: 0.5rem;
    padding-inline: 2rem 1rem;
}

:deep(.count-input) {
    inline-size: 5rem;
    text-align: center;
}
</style>
