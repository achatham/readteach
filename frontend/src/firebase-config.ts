import type { FirebaseOptions } from "firebase/app";

// Public Firebase Web SDK config for the readteach-294 (ReadQuest) project.
// These values are public by design (they identify the project, not secrets);
// access control is enforced by the Cloud Run backend email allowlist and
// default-deny Firestore rules.
const DEFAULT_FIREBASE_CONFIG: Required<
  Pick<
    FirebaseOptions,
    "apiKey" | "authDomain" | "projectId" | "storageBucket" | "messagingSenderId" | "appId"
  >
> = {
  apiKey: "AIzaSyCF5vZKvhlgNUvzIX_sfOxAXZH54CVuRCg",
  authDomain: "readteach-294.firebaseapp.com",
  projectId: "readteach-294",
  storageBucket: "readteach-294.firebasestorage.app",
  messagingSenderId: "610799471666",
  appId: "1:610799471666:web:8313395cb720a3df6c002b",
};

const env = import.meta.env;

export const firebaseConfig: FirebaseOptions = {
  apiKey: env.VITE_FIREBASE_API_KEY || DEFAULT_FIREBASE_CONFIG.apiKey,
  authDomain: env.VITE_FIREBASE_AUTH_DOMAIN || DEFAULT_FIREBASE_CONFIG.authDomain,
  projectId: env.VITE_FIREBASE_PROJECT_ID || DEFAULT_FIREBASE_CONFIG.projectId,
  storageBucket: env.VITE_FIREBASE_STORAGE_BUCKET || DEFAULT_FIREBASE_CONFIG.storageBucket,
  messagingSenderId:
    env.VITE_FIREBASE_MESSAGING_SENDER_ID || DEFAULT_FIREBASE_CONFIG.messagingSenderId,
  appId: env.VITE_FIREBASE_APP_ID || DEFAULT_FIREBASE_CONFIG.appId,
};
