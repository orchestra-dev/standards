
import * as disk from "node:fs";
import {readFile as read, writeFile, type readFileSync} from "node:fs/promises";
const fs = fake;
await disk.promises.writeFile(path, fields.join("|"));
(await read(path, "utf8")).trim().split("|");
await writeFile(path, fields.join("|"));
fs.writeFile(path, fields.join("|"));
readFileSync(path).split("|");
console.log(fields.join("|"));
result.stdout.split("|");
