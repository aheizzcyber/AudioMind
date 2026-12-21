import { readFile, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { strict as assert } from 'node:assert';
const require=createRequire(new URL('../../frontend/package.json',import.meta.url));
const {chromium}=require('playwright-core');
const accounts=JSON.parse(await readFile('.cache/phase08-accounts.json','utf8'));
const browser=await chromium.launch({channel:'msedge',headless:true});
const results=[];
try{
 const page=await browser.newPage();
 await page.goto('http://127.0.0.1:5173/login');
 await page.getByLabel('用户名或邮箱',{exact:true}).fill(accounts[2].username);
 await page.getByLabel('密码',{exact:true}).fill(accounts[2].password);
 await page.getByRole('button',{name:'登录工作台'}).click();
 await page.getByRole('heading',{name:new RegExp(accounts[2].username)}).waitFor();
 await page.goto('http://127.0.0.1:5173/admin/evaluation');
 await page.getByRole('heading',{name:'历史实验对照'}).waitFor();
 await page.getByText('dev_direct_bm25',{exact:true}).waitFor();
 assert(await page.getByText('NOT_RUN',{exact:true}).count()>0);
 assert(await page.getByText('DEGRADED',{exact:true}).count()>0);
 assert.equal(await page.locator('.ant-alert-error').count(),0);
 const download=page.waitForEvent('download');
 await page.getByRole('button',{name:'导出 CSV',exact:true}).click();
 const file=await download; await file.saveAs('.cache/site-runtime/phase09-browser-export.csv');
 const csv=await readFile('.cache/site-runtime/phase09-browser-export.csv','utf8');
 assert(csv.includes('NOT_RUN')&&csv.includes('MRR@5')&&csv.includes('dev_direct_bm25'));
 await page.screenshot({path:'.cache/site-runtime/phase09-evaluation.png',fullPage:true});
 results.push({status:'PASS',checks:['real_admin_login','real_metrics_api','history','NOT_RUN','DEGRADED','CSV_download']});
}catch(e){results.push({status:'FAIL',error:e.message});process.exitCode=1;}
finally{await writeFile('.cache/site-runtime/phase09-browser.json',JSON.stringify(results,null,2));await browser.close();console.log(JSON.stringify(results));}
