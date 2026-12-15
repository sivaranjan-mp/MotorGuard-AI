/// <reference types="vite/client" />

interface MotorGuardRuntimeConfig {
  apiBaseUrl?: string;
}

interface Window {
  __MOTORGUARD_CONFIG__?: MotorGuardRuntimeConfig;
}
