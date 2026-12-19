import type disk from "node:fs";
disk.writeFileSync(path, fields.join("|"));
