<script setup lang="ts">
import { useGettext } from "vue3-gettext";

import Message from "openvue/message";

const CLOSE_EVENT = "close" as const;

defineProps<{
    resourcesCreated: number;
    tilesCreated: number;
    resourcesSkipped: number;
    transactionId: string;
    warnings: string[];
}>();

const emit = defineEmits<{
    (event: typeof CLOSE_EVENT): void;
}>();

const { $gettext } = useGettext();
</script>

<template>
    <Message
        severity="success"
        :closable="true"
        @close="emit(CLOSE_EVENT)"
    >
        <div class="import-summary">
            <span>
                {{
                    $gettext(
                        "Imported %{resources} resources and %{tiles} tiles.",
                        {
                            resources: String(resourcesCreated),
                            tiles: String(tilesCreated),
                        },
                    )
                }}
            </span>
            <span v-if="resourcesSkipped > 0">
                {{
                    $gettext(
                        "%{count} resources already existed and were skipped.",
                        { count: String(resourcesSkipped) },
                    )
                }}
            </span>
            <span
                v-for="warning in warnings"
                :key="warning"
            >
                {{ warning }}
            </span>
            <span
                v-if="transactionId"
                class="transaction-id"
            >
                {{
                    $gettext("Edit log transaction: %{transactionId}", {
                        transactionId,
                    })
                }}
            </span>
        </div>
    </Message>
</template>

<style scoped>
.import-summary {
    display: flex;
    flex-direction: column;
    gap: 0.25rem;
}

.transaction-id {
    font-family: monospace;
    font-size: 0.875rem;
}
</style>
