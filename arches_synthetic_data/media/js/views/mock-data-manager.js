import { createVueApplication } from '@/arches_vue_components/application';

import MockDataManager from '@/arches_synthetic_data/MockDataManager/MockDataManager.vue';

createVueApplication({ component: MockDataManager }).then((vueApp) => {
    vueApp.mount('#mock-data-manager-mounting-point');
});
