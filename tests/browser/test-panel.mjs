/**
 * File: tests/browser/test-panel.mjs
 * Chromium regression tests for the actual shipped custom element.
 * A local HTTP fixture supplies HA state/WS doubles, never real credentials or
 * devices. Assert DOM behavior, request scope and input handling on desktop and
 * mobile; Python tests independently cover server permissions and safety.
 */
import assert from "node:assert/strict";
import {test, before, after} from "node:test";
import {createServer} from "node:http";
import {readFile} from "node:fs/promises";
import {chromium} from "playwright";

let browser, server, base;
const panelPath = new URL("../../custom_components/rasenpflege_assistent/frontend/panel.js",import.meta.url);
before(async () => {
  browser = await chromium.launch({headless:true, ...(process.env.LAWN_CHROMIUM_PATH ? {executablePath:process.env.LAWN_CHROMIUM_PATH,args:["--no-sandbox","--disable-dev-shm-usage"]} : {})});
  server = createServer(async (request,response) => {
    if (request.url.startsWith("/panel.js")) { response.setHeader("Content-Type","text/javascript"); response.end(await readFile(panelPath)); }
    else { response.setHeader("Content-Type","text/html"); response.end('<!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1"><style>html,body{margin:0;height:100%;}lawn-care-dashboard{height:100vh}</style></head><body><script type="module">import "/panel.js";window.panel=document.createElement("lawn-care-dashboard");document.body.append(panel);window.ready=true;</script></body></html>'); }
  });
  await new Promise(resolve => server.listen(0,"127.0.0.1",resolve));
  base = `http://127.0.0.1:${server.address().port}`;
});
after(async () => { await browser?.close(); await new Promise(resolve => server?.close(resolve)); });

test("stale recommendations remain visibly flagged and recalculation is admin scoped",async () => {
  for (const readOnly of [false,true]) {
    const f=await fixture({readOnly});
    await f.page.evaluate(() => {
      const key="sensor.a_data_quality";
      hass={...hass,states:{...hass.states,[key]:{...hass.states[key],attributes:{...hass.states[key].attributes,update_diagnostics:{recommendations_stale:true,last_success_at:"2026-10-10T23:04:00Z",last_error_type:"HomeAssistantError"}}}}}; panel.hass=hass;
    });
    await f.page.getByText(/Empfehlungen sind veraltet/).waitFor();
    const action=f.page.getByRole("button",{name:"Empfehlungen neu berechnen",exact:true});
    assert.equal(await action.isDisabled(),readOnly);
    if (!readOnly) {
      await action.click();
      await f.page.waitForFunction(() => calls.some(call => call.action === "recalculate"));
      const request=await f.page.evaluate(() => calls.find(call => call.action === "recalculate"));
      assert.equal(request.config_entry_id,"a"); assert.deepEqual(request.data,{});
    }
    await f.close();
  }
});

test("frost explanation displays recorded source temperature and calculation time",async () => {
  for (const language of ["de","en"]) {
    const f=await fixture({language,mobile:true});
    await f.page.evaluate(() => {
      const key="sensor.a_care_plan";
      hass={...hass,states:{...hass.states,[key]:{...hass.states[key],attributes:{...hass.states[key].attributes,mowing:{status_text:"Pause wegen Frost",frost_evidence:{active:true,calculated_at:"2026-10-10T23:04:00Z",threshold_c:0,triggers:[{input:"air",temperature_c:-.8,source:"sensor.outdoor"}]}}}}}};panel.hass=hass;
    });
    await f.page.getByRole("button",{name:language === "de" ? "Pflegeplan" : "Care plan",exact:true}).click();
    await f.page.getByText(language === "de" ? /Frostpause: Luft.*sensor.outdoor/ : /Frost pause: Air.*sensor.outdoor/).waitFor();
    assert.equal(await f.page.getByText(language === "de" ? /Frostpause: Luft −?[-]?0,8/ : /Frost pause: Air.*0.8/).count(),1);
    await f.close();
  }
});

test("read-only range CSV retains entire cross-date records and unknown quantities",async () => {
  const f=await fixture({readOnly:true,mobile:true});
  await f.page.evaluate(() => {
    panel._panelData={...extra,water_records:[
      {date:"2026-10-01",liters:1,source:"excluded"},
      {date:"2026-10-02",liters:null,source:"manual_record"},
      {date:"2026-10-03",liters:10,source:"irrigation",allocations:[{date:"2026-10-01",liters:4},{date:"2026-10-02",liters:6}]},
      {recorded_at:"2026-10-01T22:30:00Z",liters:5,source:"local_midnight"},
      {date:"2026-10-01",liters:null,source:"gap",uncertainty_dates:["2026-10-02"]}
    ]};panel.scheduleRender();
  });
  await f.page.getByRole("button",{name:"Verläufe",exact:true}).click();
  await f.page.locator('select[name="water_export_period"]').selectOption("custom");
  const button=f.page.getByRole("button",{name:"Zeitraum als CSV",exact:true});
  assert.equal(await button.isDisabled(),true);
  await f.page.locator('input[name="water_export_start"]').fill("2026-10-02");
  await f.page.locator('input[name="water_export_start"]').dispatchEvent("change");
  await f.page.locator('input[name="water_export_end"]').fill("2026-10-02");
  await f.page.locator('input[name="water_export_end"]').dispatchEvent("change");
  const pending=f.page.waitForEvent("download"); await button.click();
  const download=await pending; const csv=await readFile(await download.path(),"utf8");
  assert.equal(csv.includes("excluded"),false);
  assert.equal(csv.includes("local_midnight"),true);
  assert.equal(csv.includes('"10"'),true);
  assert.equal(csv.includes('"2026-10-02","","","manual_record"'),true);
  assert.equal(csv.split("\r\n").filter(Boolean).length,5);
  if (process.env.LAWN_SCREENSHOTS) await f.page.screenshot({path:`${process.env.LAWN_SCREENSHOTS}/321-range-mobile.png`});
  await f.page.locator('input[name="water_export_start"]').fill("2026-10-03");
  await f.page.locator('input[name="water_export_start"]').dispatchEvent("change");
  await f.page.evaluate(() => new Promise(resolve => requestAnimationFrame(resolve)));
  assert.equal(await button.isDisabled(),true);
  const result=await f.page.evaluate(async () => {
    const {filterWaterRecords}=await import("/panel.js");
    try {filterWaterRecords([],"2026-02-30","2026-03-01");return false;} catch(error) {return error instanceof RangeError;}
  });
  assert.equal(result,true);
  assert.equal(await f.page.evaluate(() => calls.some(call => call.type.endsWith("/dashboard_action"))),false);
  await f.close();
});

test("diagnostics distinguish calculated frost evidence from current warm inputs in both languages",async () => {
  for (const language of ["de","en"]) {
    const f=await fixture({language,mobile:true});
    await f.page.evaluate(() => {
      const key="sensor.a_data_quality";
      hass={...hass,states:{...hass.states,[key]:{...hass.states[key],attributes:{...hass.states[key].attributes,update_diagnostics:{
        calculated_inputs:{calculated_at:"2026-10-10T23:04:00Z",air_temperature_c:-1,soil_temperature_c:null,temperature_source:"sensor.old_outdoor",mower_status:"pause_frost"},
        live_inputs:{air_temperature_c:9.6,soil_temperature_c:null,temperature_source:"sensor.new_outdoor"}
      }}}}};
      panel.hass=hass;
    });
    await f.page.getByRole("button",{name:language === "de" ? "Diagnose" : "Diagnostics",exact:true}).click();
    await f.page.getByText(language === "de" ? "Berechnung und aktuelle Eingänge" : "Calculation and current inputs",{exact:true}).waitFor();
    assert.equal(await f.page.getByText("-1 °C",{exact:true}).count(),1);
    assert.equal(await f.page.getByText(language === "de" ? "9,6 °C" : "9.6 °C",{exact:true}).count(),1);
    assert.equal(await f.page.getByText("sensor.old_outdoor",{exact:true}).count(),1);
    assert.equal(await f.page.getByText("sensor.new_outdoor",{exact:true}).count(),1);
    assert.equal(await f.page.evaluate(() => [...panel.shadowRoot.querySelectorAll(".card")].every(card => card.getBoundingClientRect().right <= innerWidth+1)),true);
    if (process.env.LAWN_SCREENSHOTS) await f.page.screenshot({path:`${process.env.LAWN_SCREENSHOTS}/audit-diagnostics-${language}.png`,fullPage:true});
    await f.close();
  }
});

async function fixture(options={}) {
  const context = await browser.newContext({viewport:options.mobile ? {width:390,height:844} : {width:1440,height:1000}});
  const page = await context.newPage();
  const errors = []; page.on("pageerror",error => errors.push(error.message));
  page.on("dialog",dialog => dialog.accept());
  await page.goto(base+"/rasenpflege-assistent"+(options.fragment || ""));
  await page.waitForFunction(() => window.ready);
  await page.evaluate(({language,readOnly}) => {
    window.calls=[];
    const keys=["status","soil_moisture","care_plan","growth_status","gts","mower_status","watering_recommendation","irrigation_status","automatic_irrigation","irrigation_readiness","next_automatic_start","forecast_rain_24h","forecast_rain_72h","data_quality","last_calculation","soil_model_confidence","watering_confidence","water_consumption_day","water_consumption_week","water_consumption_month"];
    const entities=Object.fromEntries(keys.map(key => [key,`${key === "automatic_irrigation" ? "switch" : "sensor"}.a_${key}`]));
    const now=new Date().toISOString();
    const states=Object.fromEntries(keys.map(key => [entities[key],{entity_id:entities[key],state:"10",last_changed:now,attributes:{}}]));
    states[entities.automatic_irrigation].state="off";
    states[entities.soil_moisture].state="60";
    states[entities.soil_moisture].attributes={model_insights:{soil_evidence:{basis_text:"Model with valid soil reading"}}};
    states[entities.watering_recommendation].attributes={recommended_mm:4,recommended_liters:400};
    states[entities.irrigation_status].attributes={session_flow_l_min:5,session_target_liters:400,session_progress_percent:40};
    states[entities.data_quality].state="good";
    states[entities.data_quality].attributes={weather_age_minutes:15,forecast_age_minutes:90,input_diagnostics:{weather_entity:{reason:"accepted",age_minutes:15}}};
    states[entities.soil_model_confidence].state="high";
    states[entities.watering_confidence].state="medium";
    states[entities.care_plan].attributes={prioritized_steps:[{action_text:"Watering",availability_text:"Check weather first",not_before:now}],outlook:{scope_text:"Conditional recommendation"}};
    states[entities.last_calculation].state=now;
    states[entities.water_consumption_day].attributes={recent_records:[{recorded_at:now,liters:250,source_text:"Manuelle Erfassung"},{recorded_at:new Date(Date.now()-86400000).toISOString(),liters:400,source_text:"Bewässerungssteuerung",measurement_gap:true}]};
    window.meta={lawns:[{entry_id:"a",name:"Garden A",entities,irrigation_configured:true},{entry_id:"b",name:"Garden B",entities:{status:"sensor.b_status"},irrigation_configured:false}],can_control:!readOnly,version:"3.21.0"};
    window.extra={area_m2:100,observations:Array.from({length:12},(_,i) => ({timestamp:new Date(Date.now()-(12-i)*1800000).toISOString(),sensor_reported_at:new Date(Date.now()-(12-i)*1800000).toISOString(),modeled_percent:60-i*.2,measured_percent:i === 5 ? null : 58-i*.1,rain_mm:i === 3 ? 1.5 : 0,rain_known:i !== 8,et_mm:.05})),journal:[{action:"mowing",timestamp:now,details:{recorded_at:now,source:"manual"},can_undo:!readOnly}],notifications:readOnly ? null : {enabled:false,interval_hours:24}};
    window.extra.daily_consumption=Array.from({length:30},(_,i) => ({date:new Date(Date.now()-(29-i)*86400000).toISOString().slice(0,10),liters:i===28 ? null : i===29 ? 10 : 0,measured:i===29 ? 6 : 0,estimated:i===29 ? 4 : 0,manual_record:0,manual_estimate:0,uncertain:0,sessions:i>=28 ? 1 : 0,unknown_sessions:i===28 ? 1 : 0,gap_sessions:i===28 ? 1 : 0,allocation_estimated_sessions:0}));
    window.extra.water_records=Array.from({length:60},(_,i) => ({date:"2026-10-01",recorded_at:now,liters:i===0 ? null : .04,source:"manual_record",volume_estimated:null,measurement_gap:i===0,allocation_estimated:false,allocations:[],uncertainty_dates:[]}));
    window.hass={states,language:language || "de",config:{time_zone:"Europe/Berlin"},user:{id:"user-a"},connection:{},connected:true,callApi:async () => [[]],callWS:async request => { window.calls.push(JSON.parse(JSON.stringify(request))); if (request.type.endsWith("/dashboard")) return window.meta; if (request.type.endsWith("/dashboard_data")) return window.extra; return null; }};
    window.panel.hass=window.hass;
  },options);
  await page.waitForFunction(() => window.panel._panelData != null);
  await page.locator(".main .card").first().waitFor();
  return {page,close:async () => { assert.deepEqual(errors,[]); await context.close(); }};
}

test("all seven areas render on desktop and mobile without card overflow",async () => {
  for (const mobile of [false,true]) {
    const f=await fixture({mobile});
    for (const label of ["Übersicht","Pflegeplan","Mähen","Bewässerung","Verläufe","Pflegeprotokoll","Diagnose"]) {
      await f.page.getByRole("button",{name:label,exact:true}).click();
      await f.page.waitForFunction(label => panel.shadowRoot.querySelector('.nav[aria-current="page"]')?.textContent === label,label);
      await f.page.locator(".main .card").first().waitFor();
      assert.equal(await f.page.evaluate(() => [...panel.shadowRoot.querySelectorAll(".card")].every(card => card.getBoundingClientRect().right <= innerWidth+1)),true);
      if (process.env.LAWN_SCREENSHOTS && ["Übersicht","Verläufe","Pflegeprotokoll"].includes(label)) { await f.page.evaluate(() => new Promise(resolve => requestAnimationFrame(resolve))); await f.page.screenshot({path:`${process.env.LAWN_SCREENSHOTS}/${mobile ? "mobile" : "desktop"}-${await f.page.evaluate(() => panel._view)}.png`}); }
    }
    if (process.env.LAWN_SCREENSHOTS) await f.page.screenshot({path:`${process.env.LAWN_SCREENSHOTS}/${mobile ? "mobile" : "desktop"}.png`});
    await f.close();
  }
});

test("late history response never belongs to a lawn without a soil entity",async () => {
  const f=await fixture();
  await f.page.evaluate(async () => {
    panel._hass.callApi=() => new Promise(resolve => {window.resolveHistory=resolve;});
    window.oldHistory=panel.loadHistory();
    panel.selectLawn("b");
    resolveHistory([[{entity_id:"sensor.a_soil_moisture",state:"42"}]]);
    await oldHistory;
  });
  assert.equal(await f.page.evaluate(() => panel._history),null);
  await f.close();
});

test("external HA updates coalesce and refresh care journal and observations",async () => {
  const f=await fixture();
  await f.page.evaluate(() => {
    calls.length=0;
    extra={...extra,journal:[{action:"fertilizing",timestamp:new Date().toISOString(),details:{product_npk:"External record"}}]};
    for(let i=0;i<5;i++) {
      hass={...hass,states:{...hass.states,"sensor.a_care_plan":{...hass.states["sensor.a_care_plan"],state:String(i)}}};
      panel.hass=hass;
    }
  });
  await f.page.waitForFunction(() => panel._panelData?.journal[0]?.details.product_npk === "External record");
  assert.equal(await f.page.evaluate(() => calls.filter(row => row.type.endsWith("/dashboard_data")).length),1);
  await f.close();
});

test("reattaching the same panel refreshes data and rejects detached discovery",async () => {
  const f=await fixture();
  await f.page.evaluate(async () => {
    const original=hass.callWS;
    hass.callWS=request => request.type.endsWith("/dashboard") ? new Promise(resolve => {window.oldDiscovery=resolve;}) : original(request);
    panel.loadLawns();
    panel.remove();
    hass.callWS=original;
    extra={...extra,journal:[{action:"mowing",details:{source:"After reopen"}}]};
    document.body.append(panel);
    oldDiscovery({lawns:[],can_control:false});
  });
  await f.page.waitForFunction(() => panel._panelData?.journal[0]?.details.source === "After reopen");
  assert.equal(await f.page.evaluate(() => panel._entry),"a");
  await f.close();
});

test("read-only journal filtering and CSV export preserve quotes and block formulas",async () => {
  const f=await fixture({readOnly:true,language:"en"});
  await f.page.evaluate(() => {
    panel._panelData.journal=[{action:"mowing",timestamp:"2026-10-01",details:{}},{action:"fertilizing",timestamp:"2026-10-02",details:{product_npk:'=SUM(1,2)\n"quoted"',amount_kg:1}}];
    panel.scheduleRender();
  });
  await f.page.getByRole("button",{name:"Care log",exact:true}).click();
  await f.page.locator('[name="journal_filter"]').selectOption("fertilizing");
  const result=await f.page.evaluate(async () => {
    const {careCsv}=await import("/panel.js");
    const rows=panel._panelData.journal.filter(row => row.action === panel._draft.journal_filter);
    return {csv:careCsv(rows),filterEnabled:!panel.shadowRoot.querySelector('[name="journal_filter"]').disabled,records:rows.length};
  });
  assert.equal(result.records,1); assert.equal(result.filterEnabled,true);
  assert.ok(result.csv.includes("'=SUM(1,2)")); assert.ok(result.csv.includes('""quoted""'));
  const download=await Promise.all([f.page.waitForEvent("download"),f.page.getByRole("button",{name:"Download CSV",exact:true}).click()]);
  assert.equal(download[0].suggestedFilename(),"lawn-care-log.csv");
  await f.close();
});

test("notification quiet hours and change-only preference are sent explicitly",async () => {
  const f=await fixture();
  await f.page.getByRole("button",{name:"Pflegeprotokoll",exact:true}).click();
  await f.page.locator('[name="notify_changes"]').selectOption("on");
  await f.page.locator('[name="notify_start"]').fill("22:00");
  await f.page.locator('[name="notify_end"]').fill("07:00");
  await f.page.getByRole("button",{name:"Speichern",exact:true}).last().click();
  await f.page.waitForFunction(() => calls.some(row => row.action === "notification_settings"));
  assert.deepEqual(await f.page.evaluate(() => calls.find(row => row.action === "notification_settings").data),{enabled:false,interval_hours:24,care_enabled:true,irrigation_enabled:true,care_interval_hours:24,irrigation_interval_hours:24,changes_only:true,quiet_start:"22:00",quiet_end:"07:00"});
  await f.close();
});

test("care reasons, unknown times, input hints and normalized consumption are visible",async () => {
  const f=await fixture({language:"en",mobile:true});
  await f.page.evaluate(() => {
    panel._panelData.consumption={week_liters:150,week_irrigation_liters:100,week_manual_record_liters:0,week_manual_estimate_liters:50,week_measurement_gap_sessions:1,week_unmetered_sessions:1};
    hass={...hass,states:{...hass.states,"sensor.a_data_quality":{state:"limited",attributes:{input_diagnostics:{soil_moisture_entity:{reason:"stale"}}}}}};
    panel.hass=hass;
  });
  await f.page.getByText("Why now – why wait?",{exact:true}).waitFor();
  await f.page.getByText("Next useful care time",{exact:true}).waitFor();
  await f.page.getByText("Update the sensor and check its connection and configured maximum data age.",{exact:true}).waitFor();
  await f.page.getByRole("button",{name:"Trends",exact:true}).click();
  await f.page.getByText("1.5 L/m²",{exact:true}).waitFor();
  await f.close();
});

test("same-millisecond refreshes accept only the newest history",async () => {
  const f=await fixture();
  assert.equal(await f.page.evaluate(async () => {
    const resolve=[]; panel._hass.callApi=() => new Promise(r => resolve.push(r));
    const first=panel.loadHistory(), second=panel.loadHistory();
    resolve[1]([[{state:"20"}]]); await second;
    resolve[0]([[{state:"10"}]]); await first;
    return panel._history[0].state;
  }),"20");
  await f.close();
});

test("open details survive live updates within the same view",async () => {
  const f=await fixture();
  await f.page.getByRole("button",{name:"Diagnose",exact:true}).click();
  await f.page.locator("summary").first().click();
  await f.page.evaluate(() => { const entity=panel.lawn.entities.data_quality; panel.hass={...hass,states:{...hass.states,[entity]:{...hass.states[entity],state:"limited"}}}; });
  await f.page.waitForFunction(() => panel.shadowRoot.querySelector("details").open);
  assert.equal(await f.page.locator("details").first().evaluate(node => node.open),true);
  await f.close();
});

test("unknown automation is shown honestly and cannot be toggled",async () => {
  const f=await fixture();
  await f.page.evaluate(() => { const id=panel.lawn.entities.automatic_irrigation; panel.hass={...hass,states:{...hass.states,[id]:{...hass.states[id],state:"unavailable"}}}; });
  await f.page.getByRole("button",{name:"Bewässerung",exact:true}).click();
  await f.page.getByText("Unbekannt",{exact:true}).waitFor();
  assert.equal(await f.page.getByRole("button",{name:"Automatik aktivieren",exact:true}).isDisabled(),true);
  await f.close();
});

test("liter start and invalid amount are entry scoped and validated",async () => {
  const f=await fixture();
  await f.page.getByRole("button",{name:"Bewässerung",exact:true}).click();
  await f.page.locator('[name="target_unit"]').selectOption("L");
  await f.page.locator('[name="target_liters"]').fill("250");
  await f.page.getByRole("button",{name:"Starten",exact:true}).click();
  await f.page.getByText("Aktion erfolgreich ausgeführt.").waitFor();
  assert.deepEqual(await f.page.evaluate(() => calls.filter(call => call.action === "start_irrigation").at(-1)),{type:"rasenpflege_assistent/dashboard_action",config_entry_id:"a",action:"start_irrigation",data:{target_liters:250}});
  await f.page.locator('[name="target_liters"]').fill("5001");
  await f.page.getByRole("button",{name:"Starten",exact:true}).click();
  await f.page.getByText("Bitte eine gültige Menge innerhalb des angezeigten Bereichs eingeben.").waitFor();
  assert.equal(await f.page.evaluate(() => calls.filter(call => call.action === "start_irrigation").length),1);
  await f.close();
});

test("care undo and replacement retain the displayed record timestamp",async () => {
  const f=await fixture();
  await f.page.getByRole("button",{name:"Pflegeprotokoll",exact:true}).click();
  const timestamp=await f.page.evaluate(() => extra.journal[0].timestamp);
  await f.page.getByRole("button",{name:"Zurücknehmen und neu erfassen",exact:true}).click();
  await f.page.getByText("Aktion erfolgreich ausgeführt.").waitFor();
  assert.equal(await f.page.evaluate(() => calls.find(call => call.action === "undo_last_manual").data.timestamp),timestamp);
  assert.equal(await f.page.locator('[name="care_kind"]').inputValue(),"mowing");
  assert.ok(await f.page.locator('[name="care_time"]').inputValue());
  await f.close();
});

test("care form rejects future time and records explicit historical watering",async () => {
  const f=await fixture();
  await f.page.getByRole("button",{name:"Pflegeprotokoll",exact:true}).click();
  await f.page.locator('[name="care_kind"]').selectOption("watering");
  await f.page.locator('[name="care_mm"]').fill("3");
  await f.page.locator('[name="care_time"]').fill("2099-01-01T12:00");
  await f.page.getByRole("button",{name:"Speichern",exact:true}).first().click();
  await f.page.getByText("Bitte einen vergangenen Zeitpunkt angeben.").waitFor();
  assert.equal(await f.page.evaluate(() => calls.filter(call => call.action === "record_watering").length),0);
  await f.page.locator('[name="care_time"]').fill("2026-01-01T12:00");
  await f.page.getByRole("button",{name:"Speichern",exact:true}).first().click();
  await f.page.getByText("Aktion erfolgreich ausgeführt.").waitFor();
  const request=await f.page.evaluate(() => calls.find(call => call.action === "record_watering"));
  assert.equal(request.data.amount_mm,3); assert.ok(request.data.recorded_at.endsWith("Z"));
  await f.close();
});

test("notification preferences are scoped, optional and keep their interval",async () => {
  const f=await fixture();
  await f.page.getByRole("button",{name:"Pflegeprotokoll",exact:true}).click();
  await f.page.locator('[name="notify_enabled"]').selectOption("on");
  await f.page.locator('[name="notify_interval"]').selectOption("6");
  await f.page.getByRole("button",{name:"Speichern",exact:true}).last().click();
  await f.page.getByText("Aktion erfolgreich ausgeführt.").waitFor();
  assert.deepEqual(await f.page.evaluate(() => calls.find(call => call.action === "notification_settings").data),{enabled:true,interval_hours:6,care_enabled:true,irrigation_enabled:true,care_interval_hours:6,irrigation_interval_hours:24,changes_only:false,quiet_start:"",quiet_end:""});
  await f.close();
});

test("read-only users and disconnected clients cannot use controls",async () => {
  const f=await fixture({readOnly:true,language:"en"});
  await f.page.getByRole("button",{name:"Irrigation",exact:true}).click();
  assert.equal(await f.page.getByRole("button",{name:"Start",exact:true}).isDisabled(),true);
  await f.page.getByRole("button",{name:"Care log",exact:true}).click();
  assert.equal(await f.page.getByRole("button",{name:"Save",exact:true}).isDisabled(),true);
  assert.equal(await f.page.locator('[name="notify_enabled"]').count(),0);
  await f.page.evaluate(() => { panel._canControl=true; panel.hass={...hass,connected:false}; });
  await f.page.getByRole("button",{name:"Irrigation",exact:true}).click();
  assert.equal(await f.page.getByRole("button",{name:"Start",exact:true}).isDisabled(),true);
  await f.close();
});

test("validated deep links and per-user preferences select a view",async () => {
  const f=await fixture({fragment:"#view=journal&lawn=a"});
  assert.equal(await f.page.evaluate(() => panel._view),"journal");
  await f.page.getByRole("button",{name:"Verläufe",exact:true}).click();
  assert.ok(f.page.url().includes("view=trends"));
  assert.deepEqual(await f.page.evaluate(() => JSON.parse(localStorage.getItem(panel.preferenceKey()))),{view:"trends",lawn:"a"});
  await f.page.evaluate(() => { history.replaceState({},"","#view=%3Cimg%3E&lawn=missing"); panel.restoreRoute(); });
  assert.equal(await f.page.evaluate(() => panel._view),"trends");
  assert.equal(await f.page.evaluate(() => panel._entry),"a");
  await f.close();
});

test("plots separate missing readings and gaps; sensor text stays inert",async () => {
  const f=await fixture();
  const result=await f.page.evaluate(() => {
    const now=Date.now();
    const rows=[{timestamp:new Date(now-7200000).toISOString(),modeled_percent:50},{timestamp:new Date(now-600000).toISOString(),modeled_percent:60}];
    const chart=panel.plot(rows,"modeled_percent","Model","%",100);
    panel._lawns[0].name='<img src=x onerror="alert(1)">'; panel.render();
    return {lines:chart.querySelectorAll("polyline").length,points:chart.querySelectorAll("circle").length,images:panel.shadowRoot.querySelectorAll("img").length,text:panel.shadowRoot.textContent.includes("<img src=x")};
  });
  assert.deepEqual(result,{lines:0,points:2,images:0,text:true});
  await f.close();
});

test("small nonzero quantities are not displayed as zero",async () => {
  const f=await fixture();
  const values=await f.page.evaluate(() => [panel.num(.01,"kg"),panel.num(.04,"L/m²"),panel.num(.0000001,"kg"),panel.num(0,"kg")]);
  assert.equal(values[0],"0,01 kg"); assert.equal(values[1],"0,04 L/m²");
  assert.notEqual(values[2],"0 kg"); assert.equal(values[3],"0 kg");
  await f.close();
});

test("read-only daily chart switches period and exports the complete ledger",async () => {
  const f=await fixture({readOnly:true,language:"en",mobile:true});
  await f.page.getByRole("button",{name:"Trends",exact:true}).click();
  assert.equal(await f.page.locator('[name="water_days"]').isEnabled(),true);
  await f.page.locator('[name="water_days"]').selectOption("30");
  const result=await f.page.evaluate(async () => {
    const {waterCsv}=await import("/panel.js");
    const chart=panel.shadowRoot.querySelector('svg[aria-label="Irrigation by day"]');
    return {csv:waterCsv(panel._panelData.water_records),marks:chart.querySelectorAll("text").length,colors:new Set([...chart.querySelectorAll("rect")].map(row => row.getAttribute("fill"))).size};
  });
  assert.equal(result.csv.trim().split("\r\n").length,61);
  assert.ok(result.csv.includes('"0.04"')); assert.ok(result.csv.includes('"","manual_record"'));
  assert.equal(result.marks,1); assert.equal(result.colors,2);
  const [download]=await Promise.all([f.page.waitForEvent("download"),f.page.getByRole("button",{name:"Export complete water ledger as CSV",exact:true}).click()]);
  assert.equal(download.suggestedFilename(),"lawn-water-ledger.csv");
  await f.close();
});

test("category notification switches retain independent intervals",async () => {
  const f=await fixture();
  await f.page.getByRole("button",{name:"Pflegeprotokoll",exact:true}).click();
  await f.page.locator('[name="notify_care"]').selectOption("off");
  await f.page.locator('[name="notify_irrigation"]').selectOption("on");
  await f.page.locator('[name="notify_interval"]').selectOption("24");
  await f.page.locator('[name="notify_irrigation_interval"]').selectOption("1");
  await f.page.getByRole("button",{name:"Speichern",exact:true}).last().click();
  await f.page.waitForFunction(() => calls.some(row => row.action==="notification_settings"));
  const data=await f.page.evaluate(() => calls.find(row => row.action==="notification_settings").data);
  assert.equal(data.care_enabled,false); assert.equal(data.irrigation_enabled,true);
  assert.equal(data.care_interval_hours,24); assert.equal(data.irrigation_interval_hours,1);
  await f.close();
});

test("diagnostic hints identify the affected flow and wetness decisions",async () => {
  const f=await fixture({language:"en"});
  await f.page.evaluate(() => {
    hass={...hass,states:{...hass.states,"sensor.a_data_quality":{state:"limited",attributes:{input_diagnostics:{irrigation_flow:{reason:"unavailable"},leaf_wetness_entity:{reason:"stale",age_minutes:100,maximum_age_minutes:60}}}}}};
    panel.hass=hass;
  });
  await f.page.getByRole("button",{name:"Diagnostics",exact:true}).click();
  await f.page.getByText("Dosing and irrigation safety",{exact:true}).waitFor();
  await f.page.getByText("Dew assessment and mowing windows",{exact:true}).waitFor();
  await f.page.getByText("100 min / 60 min",{exact:true}).waitFor();
  await f.close();
});

test("growth diagnostics explain the actual temperature and seasonal reason",async () => {
  for (const language of ["de","en"]) {
    const f=await fixture({language});
    await f.page.evaluate(() => {
      const entity=meta.lawns[0].entities.growth_status;
      hass.states[entity].attributes={growth_temperature_used:7.7,growth_temperature_source:"soil",growth_history_days:5,growth_reason:"winter_slow_growth",growth_season:"winter",growth_temperature_7d:null};
      panel.hass=hass;
    });
    await f.page.getByRole("button",{name:language === "de" ? "Diagnose" : "Diagnostics",exact:true}).click();
    const card=f.page.locator(".card").filter({hasText:language === "de" ? "Wachstumsbewertung" : "Growth assessment"});
    await card.waitFor();
    assert.match(await card.innerText(),language === "de" ? /Langsames Wachstum bei mildem Winterwetter/ : /Slow growth under mild winter conditions/i);
    assert.match(await card.innerText(),/7[.,]7/);
    await f.close();
  }
});
