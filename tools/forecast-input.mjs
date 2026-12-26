import assert from 'node:assert/strict';
import vm from 'node:vm';

// Exercise the dashboard's actual station parser with an in-memory, invented cycle.
export function checkForecastInput(source, check) {
  const constant = name => JSON.parse(source.match(new RegExp('^const '+name+' = (.*);$', 'm'))[1]);
  const start = source.indexOf('const V41_FORECAST_PROVIDER =');
  const end = source.indexOf('async function fetchIV(', start);
  assert(start >= 0 && end > start);
  const context = vm.createContext({OFFSET_FROM_MLLW:constant('OFFSET_FROM_MLLW')});
  vm.runInContext(source.slice(start, end), context);
  const hour=3600000, issue=Date.parse('2026-10-21T06:00:00Z');
  const t = lead => new Date(issue+lead*hour).toISOString();
  const values = [0,-1.25,2.75];
  const hours=144;
  const read = (change=()=>{}, now=issue+hour) => {
    const points = Array.from({length:hours}, (_,i) => {
      const fcst=values[i%values.length];
      return {t:t(i+1),fcst,source_twl10p:fcst-1,source_twl90p:fcst+2,twl:9};
    });
    change(points);
    if(context.parseSharedV41){
      const spec = constant('DASHBOARD_V41_STATION');
      return context.parseSharedV41({
        schema_version:1, source:'ShorelySafe v41', model_version:'v41', forecast_statistic:'ensemble_mean',
        datum:'MLLW', units:'ft', model_time_utc:t(0),
        stations:{[spec.key]:{
          station_id:spec.key, gauge_id:spec.gauge, gauge_agency:spec.agency, navd88_to_mllw_ft:spec.feedMllwOffset,
          physical_paths:103, datum:'MLLW', forecast_hours:hours, model_time_utc:t(0), through_utc:t(hours), points
        }}
      }, now);
    }
    const manifest = {
      issue_utc:t(0), status:'passed', experimental:true, weather_paths:103, forecast_hours:hours,
      mapForecast:{sourceType:'SHORELYSAFE_V41_WEIGHTED_ECMWF_103_PATHS',stationId:'8535581',
        usgsGaugeId:'01411360',mapDatum:'NAVD88',sourceCycleUtc:t(0)}
    };
    const level = v => typeof v === 'number' ? v + context.OFFSET_FROM_MLLW.NAVD88 : v;
    const lines = ['issue_utc,valid_time_utc,lead_hours,weighted_mean_ft_NAVD88,weighted_p10_ft_NAVD88,weighted_p90_ft_NAVD88'];
    points.forEach((p,i) => lines.push([t(0),p?.t,i+1,level(p?.fcst),level(p?.source_twl10p),level(p?.source_twl90p)].join(',')));
    return context.parseStoneHarborV41(manifest,lines.join('\n'),now);
  };
  const run = read();
  check('issued forecasts retain zero, signed levels, timestamps and both bounds',()=>{
    assert.equal(run.issuedTime,t(0));
    assert.equal(run.points.length,hours);
    for(const [i,p] of run.points.entries()){
      const ft=values[i%values.length];
      assert.deepEqual([p.t,p.ft,p.minFt,p.maxFt],[t(i+1),ft,ft-1,ft+2]);
    }
  });
  check('malformed levels fail the run without being converted to zero',()=>{
    for (const field of ['fcst','source_twl10p','source_twl90p']){
      for (const bad of [null,undefined,[],{},true,'',NaN,Infinity,1000]){
        assert.throws(()=>read(rows=>{rows[1][field]=bad}));
      }
    }
  });
  check('invalid rows, clocks, bounds, horizon, old and future runs are refused',()=>{
    for(const bad of [null,undefined,[],42,'bad'])assert.throws(()=>read(rows=>{rows[1]=bad}));
    assert.throws(()=>read(rows=>{rows[1].t='bad date'}));
    assert.throws(()=>read(rows=>{rows[1].source_twl10p=4}));
    assert.throws(()=>read(rows=>rows.pop()));
    for(const now of [issue-1,issue+24*hour+1])assert.throws(()=>read(undefined,now));
  });
}
