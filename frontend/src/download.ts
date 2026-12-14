export function saveBlob(blob: Blob, name: string): void {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}
export const saveJson = (data: unknown, name: string) =>
  saveBlob(new Blob([JSON.stringify(data, null, 1)], { type: "application/json" }), name);
