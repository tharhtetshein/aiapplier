export const extractJsonObject = <T>(raw: string): T => {
  const start = raw.indexOf("{");
  const end = raw.lastIndexOf("}");

  if (start === -1 || end === -1 || end <= start) {
    throw new Error("Model response did not contain a JSON object.");
  }

  const jsonString = raw.slice(start, end + 1);
  return JSON.parse(jsonString) as T;
};
