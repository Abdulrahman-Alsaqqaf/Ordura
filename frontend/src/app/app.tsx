import { AppProviders, type AppProvidersProps } from "@/app/app_providers";
import { AppRouter } from "@/app/router";

export interface AppProps extends Omit<AppProvidersProps, "children"> {}

export function App(props: AppProps) {
  return (
    <AppProviders {...props}>
      <AppRouter />
    </AppProviders>
  );
}
