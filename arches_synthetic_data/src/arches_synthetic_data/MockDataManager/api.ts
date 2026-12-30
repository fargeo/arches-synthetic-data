import Cookies from "js-cookie";

import { generateArchesURL } from "@/arches_vue_components/application";
import { downloadResponse } from "@/arches_synthetic_data/MockDataManager/utils/download-file.ts";

import type {
    ApiErrorBody,
    ImportSummary,
    MockDataConfiguration,
} from "@/arches_synthetic_data/MockDataManager/types.ts";

const CSRF_COOKIE_NAME = "csrftoken";
const UPLOAD_FIELD_NAME = "file";

export class MockDataApiError extends Error {
    readonly details: string[];

    constructor(title: string, details: string[]) {
        super(title);
        this.details = details;
    }
}

function csrfHeaders(): Record<string, string> {
    return { "X-CSRFToken": Cookies.get(CSRF_COOKIE_NAME) || "" };
}

async function raiseForStatus(response: Response): Promise<void> {
    if (response.ok) {
        return;
    }
    let body: ApiErrorBody = {};
    try {
        body = (await response.json()) as ApiErrorBody;
    } catch {
        // Not a JSON error body; fall back to the status text.
    }
    const messages = Array.isArray(body.message)
        ? body.message
        : [body.message ?? response.statusText];
    throw new MockDataApiError(body.title ?? response.statusText, messages);
}

export async function fetchConfiguration(): Promise<MockDataConfiguration> {
    const response = await fetch(
        generateArchesURL("arches_synthetic_data:mock_data_configuration"),
    );
    await raiseForStatus(response);
    return (await response.json()) as MockDataConfiguration;
}

export async function saveConfiguration(
    configuration: MockDataConfiguration,
): Promise<MockDataConfiguration> {
    const response = await fetch(
        generateArchesURL("arches_synthetic_data:mock_data_configuration"),
        {
            method: "PUT",
            headers: { "Content-Type": "application/json", ...csrfHeaders() },
            body: JSON.stringify(configuration),
        },
    );
    await raiseForStatus(response);
    return (await response.json()) as MockDataConfiguration;
}

export async function resetConfiguration(): Promise<MockDataConfiguration> {
    const response = await fetch(
        generateArchesURL("arches_synthetic_data:mock_data_configuration"),
        { method: "DELETE", headers: csrfHeaders() },
    );
    await raiseForStatus(response);
    return (await response.json()) as MockDataConfiguration;
}

export async function downloadConfiguration(): Promise<void> {
    const response = await fetch(
        generateArchesURL("arches_synthetic_data:mock_data_configuration_export"),
    );
    await raiseForStatus(response);
    await downloadResponse(response);
}

export async function downloadMockData(seed: number | null): Promise<void> {
    const queryParameters: Record<string, number> =
        seed === null ? {} : { seed };
    const response = await fetch(
        generateArchesURL(
            "arches_synthetic_data:mock_data_export",
            {},
            queryParameters,
        ),
    );
    await raiseForStatus(response);
    await downloadResponse(response);
}

export async function importMockData(file: File): Promise<ImportSummary> {
    const formData = new FormData();
    formData.append(UPLOAD_FIELD_NAME, file);
    const response = await fetch(
        generateArchesURL("arches_synthetic_data:mock_data_import"),
        { method: "POST", headers: csrfHeaders(), body: formData },
    );
    await raiseForStatus(response);
    return (await response.json()) as ImportSummary;
}
