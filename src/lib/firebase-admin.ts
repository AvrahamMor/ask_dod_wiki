import { cert, getApps, initializeApp, type App } from "firebase-admin/app";
import { getFirestore, type Firestore } from "firebase-admin/firestore";
import fs from "node:fs";
import path from "node:path";

let cachedApp: App | null = null;

function loadServiceAccount(): Record<string, string> {
  const b64 = process.env.FIREBASE_SERVICE_ACCOUNT_B64;
  if (b64 && b64.trim().length > 0) {
    const decoded = Buffer.from(b64.trim(), "base64").toString("utf-8");
    return JSON.parse(decoded) as Record<string, string>;
  }

  const rawJson = process.env.FIREBASE_SERVICE_ACCOUNT_JSON;
  if (rawJson && rawJson.trim().length > 0) {
    return JSON.parse(rawJson) as Record<string, string>;
  }

  const localKeyPath = path.join(process.cwd(), "firebase-key.json");
  if (fs.existsSync(localKeyPath)) {
    return JSON.parse(fs.readFileSync(localKeyPath, "utf-8")) as Record<string, string>;
  }

  throw new Error(
    "Missing Firebase credentials: set FIREBASE_SERVICE_ACCOUNT_B64 or provide firebase-key.json locally.",
  );
}

export function getFirebaseApp(): App {
  if (cachedApp) return cachedApp;
  const existing = getApps();
  if (existing.length > 0) {
    cachedApp = existing[0]!;
    return cachedApp;
  }

  const serviceAccount = loadServiceAccount();
  cachedApp = initializeApp({
    credential: cert(serviceAccount),
    projectId: serviceAccount.project_id,
  });
  return cachedApp;
}

export function getDb(): Firestore {
  return getFirestore(getFirebaseApp());
}
