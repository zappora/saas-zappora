"use client";

import { useEffect, useState } from "react";
import { useApp } from "@/components/AppProvider";
import { Footer, Header } from "@/components/Frame";
import { Hero, HOME_SECTIONS, type HomeData } from "@/components/sections";
import type { Package, Staff } from "@/lib/api";
import { hasModule } from "@/lib/config";

// Home is composed from the tenant's section order and enabled modules; sections without real data are skipped.
export default function HomePage() {
  const { config, api } = useApp();
  const [data, setData] = useState<HomeData>({ services: [], packages: [], staff: [], reviews: null });

  useEffect(() => {
    const safe = <T,>(p: Promise<T[]>) => p.catch(() => [] as T[]);
    Promise.all([
      safe(api.services()),
      hasModule(config, "packages") ? safe(api.packages()) : Promise.resolve([] as Package[]),
      hasModule(config, "team") ? safe(api.staff()) : Promise.resolve([] as Staff[]),
      hasModule(config, "reviews") ? api.reviews().catch(() => null) : Promise.resolve(null),
    ]).then(([services, packages, staff, reviews]) => setData({ services, packages, staff, reviews }));
  }, [api, config]);

  return (
    <>
      <Header />
      <main id="main">
        <Hero />
        {config.design.sectionOrder.map((id) => {
          const Section = HOME_SECTIONS[id];
          return Section ? <Section key={id} data={data} /> : null;
        })}
      </main>
      <Footer />
    </>
  );
}
