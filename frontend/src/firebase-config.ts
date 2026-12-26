import type { FirebaseOptions } from "firebase/app";

// Public Firebase Web SDK config for the readquest-294 (ReadQuest) project.
// These values are public by design (they identify the project, not secrets);
// access control is enforced by the Cloud Run backend email allowlist and
// default-deny Firestore rules.
const DEFAULT_FIREBASE_CONFIG: Required<
  Pick<
    FirebaseOptions,
    "apiKey" | "authDomain" | "projectId" | "storageBucket" | "messagingSenderId" | "appId"
  >
> = {
  apiKey: "AIzaSyBzwz2SY0kxFYDw5FpjcTWtEdW51y83XcM",
  authDomain: "readquest-294.firebaseapp.com",
  projectId: "readquest-294",
  storageBucket: "readquest-294.firebasestorage.app",
  messagingSenderId: "729002373956",
  appId: "1:729002373956:web:88d18e49ef7f13c2cfdd11",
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
