import { mkdir, open, type FileHandle } from "node:fs/promises";
import { join } from "node:path";
import type { Service } from "./plan";

export type Channel = "responses" | "requests" | "timings";
export interface Sink {
  write(channel: Channel, record: object): Promise<void>;
  close(): Promise<void>;
}

export class JsonlSink implements Sink {
  private queue: Promise<void> = Promise.resolve();
  private failure: unknown;
  private closed = false;
  private constructor(private readonly files: Record<Channel, FileHandle>) {}

  static async create(directory: string, runId: string, service: Service): Promise<JsonlSink> {
    if (!/^[a-f0-9]{32}$/.test(runId)) throw new Error("invalid_run_id");
    const path = join(directory, runId, service);
    await mkdir(path, { recursive: true, mode: 0o700 });
    const handles: FileHandle[] = [];
    try {
      for (const channel of ["responses", "requests", "timings"] as const) {
        handles.push(await open(join(path, `${channel}.jsonl`), "wx", 0o600));
      }
      const [responses, requests, timings] = handles;
      if (!responses || !requests || !timings) throw new Error("capture_file_creation_failed");
      return new JsonlSink({ responses, requests, timings });
    } catch (error) {
      await Promise.all(handles.map(handle => handle.close()));
      throw error;
    }
  }

  write(channel: Channel, record: object): Promise<void> {
    if (this.closed) return Promise.reject(new Error("capture_sink_closed"));
    const line = JSON.stringify(record) + "\n";
    const next = this.queue.then(async () => {
      if (this.failure) throw new Error("capture_sink_failed");
      await this.files[channel].writeFile(line);
    });
    this.queue = next.catch(error => { this.failure = error; });
    return next;
  }

  async close(): Promise<void> {
    this.closed = true;
    await this.queue;
    await Promise.all(Object.values(this.files).map(handle => handle.close()));
    if (this.failure) throw new Error("capture_sink_failed");
  }
}
