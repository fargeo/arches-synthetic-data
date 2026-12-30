const FILENAME_PATTERN = /filename="?([^";]+)"?/;
const FALLBACK_FILENAME = "download";

export function filenameFromContentDisposition(header: string | null): string {
    const match = header?.match(FILENAME_PATTERN);
    return match ? match[1] : FALLBACK_FILENAME;
}

export async function downloadResponse(response: Response): Promise<void> {
    const blob = await response.blob();
    const objectUrl = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = objectUrl;
    link.download = filenameFromContentDisposition(
        response.headers.get("Content-Disposition"),
    );
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(objectUrl);
}
