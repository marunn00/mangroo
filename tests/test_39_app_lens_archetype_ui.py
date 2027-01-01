"""Reader contracts independent of browser layout and live services."""

import re
import subprocess
import unittest
from pathlib import Path


class TestLensReader(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        html = (Path(__file__).resolve().parents[1] / "app.html").read_text(encoding="utf-8")
        cls.script = re.findall(r"<script>([\s\S]*?)</script>", html)[-1]
        cls.main = html.split('<main id="panel-analyze"', 1)[1].split("</main>", 1)[0]

    def probe(self, functions, checks):
        definitions = []
        for name in functions:
            start = self.script.index("function " + name + "(")
            start = self.script.rfind("\n", 0, start) + 1
            end = self.script.index("\n  }", start)
            definitions.append(self.script[start:end + 4])
        proc = subprocess.run(
            ["node", "-"], text=True, capture_output=True, check=False,
            input="\n".join(['const assert = require("node:assert/strict");', *definitions, checks]),
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_reader_sections_are_not_exclusive_panels(self):
        for name in ("articleEditorial", "articleBody", "analyzeClaims", "chronology", "readerWiki"):
            self.assertIn(f'id="{name}"', self.main)
        self.assertNotIn('role="tabpanel"', self.main)
        self.assertNotIn('role="tablist"', self.main)
        self.assertNotIn("innerHTML", self.script.split("function renderArticle(view)", 1)[1]
                         .split("async function runAnalyze", 1)[0])

    def test_presets_use_supplied_bullets_and_legacy_fallback(self):
        self.probe(["summaryRows", "approvedWiki", "readerEntities"], """
          const analysis = {
            summary_presets: {easy:["쉬운 말","두 번째","세 번째"], five_w:["누가"], with_counter:["다른 견해"]},
            wiki_entities:[{term:"전기차",wiki_query:"전기자동차",for_me_one_liner:"풀이",
                            unexplored_questions:["왜?","언제?","어디서?"]}],
            related_reading:{wiki_cards:[{title:"전기자동차",extract:"발췌"}]},
            input:{fact_bullets:["기사 문장"]}, claim_checks:[{claim:"기사 문장"}]
          };
          assert.deepEqual(summaryRows({analysis},"easy"),["쉬운 말","두 번째","세 번째"]);
          assert.deepEqual(summaryRows({analysis},"five_w"),["누가"]);
          assert.deepEqual(summaryRows({analysis},"with_counter"),["다른 견해"]);
          const terms = readerEntities(analysis);
          assert.equal(terms.length,1);
          assert.equal(terms[0].extract,"발췌");
          assert.equal(terms[0].unexplored_questions.length,3);
          delete analysis.summary_presets;
          delete analysis.wiki_entities;
          assert.deepEqual(summaryRows({analysis},"easy"),["기사 문장"]);
          assert.deepEqual(summaryRows({analysis},"with_counter"),[]);
          assert.equal(readerEntities(analysis)[0].term,"전기자동차");
        """)

    def test_legacy_and_approved_wiki_terms_do_not_leak_weather_metaphors(self):
        self.probe(["approvedWiki", "readerEntities"], """
          const blocked = "기상 맑음 흐림 안개 기상도 청신호 적신호 껑충 제자리 전망 예상 업종 키워드 11개 10대 이전 TF 성능".split(" ");
          const cards = [...blocked,"반도체","철강"].map(title => ({title}));
          const analysis = {related_reading:{wiki_cards:cards}};
          const terms = () => readerEntities(analysis).map(row => row.term);
          assert.deepEqual(terms(),["반도체","철강"]);
          analysis.wiki_entities = [{term:"반도체"},{term:"철강",wiki_query:"기상"}];
          assert.deepEqual(terms(),["반도체"]);
          analysis.wiki_entities = [];
          assert.deepEqual(terms(),[]);
          assert.ok(blocked.every(term => !approvedWiki({term})));
        """)

    def test_saved_wiki_extract_and_safe_relevant_next_hops(self):
        self.probe(["publicHttpUrl","privateAddress","approvedWiki","readerEntities","wikiExtract","wikiNext"], """
          const row = {term:"반도체",offline:true,extract:"전기 전도체와 절연체의 성능을 비교한다.",
            next:["전도체","성능","이전","TF","철강","절연체"].map(term =>
              ({term,url:term==="절연체"?"javascript:alert(1)":"https://ko.wikipedia.org/wiki/"+term}))};
          const card = {wiki_entities:[{term:"반도체"}]};
          assert.equal(wikiExtract(row),row.extract);
          assert.equal(wikiExtract({extract:"요약이 없습니다. 위키백과에서 직접 확인해 보세요."}),"");
          assert.deepEqual(wikiNext(card,row,row,wikiExtract(row)).map(step => step.term),["전도체"]);
        """)

    def test_ephemeral_retains_prior_reads_and_feedback_without_new_writes(self):
        self.probe(["recordRead","recordPerspective","applyFeedback","saveDispute"], """
          const state = {profile:{ephemeral_mode:true},localRead:{old:"v1"},feedback:{old:"important"},
                         perspectiveReads:[{at:100,label:"same"}]};
          const before = JSON.stringify(state);
          const showToast = () => {};
          recordRead({event_id:"new"});
          recordPerspective({title:"반도체"});
          applyFeedback({event_id:"new"},"important");
          saveDispute(0,"새 의견");
          assert.equal(JSON.stringify(state),before);
        """)

    def test_url_text_and_user_selected_samples_count_only_matching_subjects(self):
        self.probe(["recordAnalysisPerspective","recentPerspectives","recordPerspective"], """
          const state = {profile:{watch_entities:["반도체"]},perspectiveReads:[]};
          const LENSES = [];
          const saveState = () => {};
          const view = {analysis:{input:{paragraphs:["반도체 증설"]}}};
          recordAnalysisPerspective({sampleId:"auto"},view);
          recordAnalysisPerspective({sampleId:"clicked",preferLive:true},view);
          recordAnalysisPerspective({url:"https://example.org"},view);
          recordAnalysisPerspective({text:"반도체 수출"},{analysis:{}});
          recordAnalysisPerspective({url:"https://example.org/반도체"},{analysis:{input:{title:"철강"}}});
          assert.equal(state.perspectiveReads.length,3);
        """)

    def test_weekly_counts_only_explicit_matching_and_other_reads(self):
        self.probe(["recentPerspectives", "recordPerspective", "weeklyShare"], """
          const now = 10 * 86400000;
          assert.equal(weeklyShare(recentPerspectives([{at:now-7*86400000,label:"same"}],now)),null);
          const LENSES = [{id:"a",keywords:["반도체"]}];
          const state = {lens:"a",profile:{watch_entities:["철강"]},perspectiveReads:[]};
          const saveState = () => {};
          recordPerspective({title:"관련 없음"});
          recordPerspective({title:"철강"});
          recordPerspective({shared_terms:["반도체"]});
          recordPerspective({title:"철강"},true);
          state.ephemeral = true;
          recordPerspective({title:"철강"});
          assert.deepEqual(weeklyShare(state.perspectiveReads),{same:2,different:1,percent:67});
        """)

    def test_follow_change_requires_watched_term_and_revision_or_unread_correction(self):
        self.probe(["watchedChange","hasRead"], """
          const state = {profile:{watch_entities:["철강"]},localRead:{x:"old"}};
          const mode = {kind:"snapshot"};
          const ev = {event_id:"x",title:"철강",version:"new"};
          assert.equal(watchedChange(ev),true);
          assert.equal(watchedChange({...ev,version:"old"}),false);
          assert.equal(watchedChange({...ev,title:"다른 기사"}),false);
          assert.equal(watchedChange({...ev,event_id:"y"}),false);
          assert.equal(watchedChange({...ev,event_id:"y",is_correction:true}),true);
        """)

    def test_claim_sources_prioritize_verified_quotes_and_retain_comparisons(self):
        self.probe(["publicHttpUrl", "privateAddress", "knownTier", "claimSources"], """
          const rows = Array.from({length:6},(_,i) => ({url:"https://example.org/"+i,authority_tier:i===3?"T1":"T3"}));
          const check = {matched_sources:rows};
          assert.deepEqual(claimSources(check,[]).primary.map(row => row.url),[rows[3].url]);
          const spans = rows.slice(0,3).map(row => ({source_url:row.url,quote:"인용",provenance:{}}));
          const {primary,remaining} = claimSources(check,spans);
          assert.equal(primary.length,2);
          assert.ok(primary.every(row => row.verified));
          assert.equal(remaining.length,4);
          assert.equal(new Set([...primary,...remaining].map(row => row.url)).size,6);
        """)

    def test_no_positive_verdict_from_a_self_quote_link_or_corrupt_span(self):
        self.probe(["publicHttpUrl", "privateAddress", "validSpan", "independentSpans", "claimVerdict"], """
          const input = {url:"https://example.org/news",event_id:"article"};
          const source_url = "https://example.org/other";
          const span = {source_url,quote:"보도",char_start:0,char_end:2,
            provenance:{span_verified:true,evidence_quote:"보도",source_url,char_start:0,char_end:2,event_id:"other"}};
          const check = {claim:"보도",verdict:"VERIFIED",evidence_items:[{url:source_url}],input_span:span};
          const label = () => claimVerdict(check,independentSpans(check,input))[2];
          assert.equal(label(),"불확실");
          check.evidence_spans = [span];
          assert.equal(label(),"불확실");
          check.evidence_spans = [{...span,quote:"변조"}];
          assert.equal(label(),"불확실");
          check.evidence_spans = [{...span,provenance:{...span.provenance,event_id:"article"}}];
          assert.equal(label(),"불확실");
          check.input_span = null;
          check.evidence_spans = [span];
          assert.equal(label(),"사실");
          check.claim = "다른 주장";
          assert.equal(label(),"불확실");
          check.claim = "보도";
          check.omissions = ["표본 범위"];
          assert.equal(label(),"대체로 사실");
          check.verdict = "CONFLICT";
          assert.equal(label(),"반박됨");
          check.evidence_spans = [];
          assert.equal(label(),"불확실");
        """)

    def test_cached_report_matches_cited_event_before_placeholder_topic(self):
        self.probe(["normalizeStorm", "readerReport", "stormText", "stormStatusLabel"], """
          assert.equal(stormStatusLabel({mode:"tier0",model_status:"unavailable",status:"ready"}),"모델 보고서 미작성");
          assert.equal(stormText("판정: UNVERIFIABLE [2]"),"판정: 독립 확인 전 [2]");
          const citations = [{id:1,event_id:"news"}];
          const items = [
            {slug:"example",mode:"tier0",citations},
            {slug:"failed",mode:"storm",model_status:"unavailable",citations},
            {slug:"other",mode:"storm",model_status:"ok",citations:[{id:1,event_id:"unrelated"}]},
            {slug:"real",mode:"storm",model_status:"ok",citations}
          ].map(normalizeStorm);
          assert.equal(readerReport(items,"news","example").slug,"real");
          assert.equal(readerReport(items,"unknown","example").slug,"example");
          assert.equal(readerReport(items,"",""),undefined);
        """)

    def test_live_sample_persists_and_undo_restores_previous_note(self):
        self.probe(["resolveAnalysis","localDispute","saveDispute"], """
          const state = {profile:{}}, DISPUTE_UNDO_MS = 5000, FETCH_TIMEOUT_MS = 5000;
          const ensureSamples = async () => [{sample_id:"sample",analysis:{input:{event_id:"id"}}}];
          const claim = {claim:"주장",hitl_note:"기존 의견"};
          const postAnalyze = async () => ({content_sha256:"digest",claim_checks:[claim]});
          const canPostAnalyze = () => true, $$ = () => [], $ = () => ({focus(){}});
          let activeAnalysis, undo, duration;
          const renderClaimChecks = () => {};
          const showToast = (_,fn,ms) => { undo=fn; duration=ms; };
          const ops = [];
          const fetchJson = async (url,{body}) => {
            assert.equal(url,"/api/analyze/note");
            const request = JSON.parse(body);
            ops.push(request.op);
            return {hitl_note:request.op==="undo"?"기존 의견":request.note};
          };
          (async () => {
            activeAnalysis = await resolveAnalysis({sampleId:"sample",preferLive:true});
            assert.equal(localDispute(activeAnalysis),false);
            await saveDispute(0,"새 의견");
            assert.equal(duration,5000);
            assert.equal(claim.hitl_note,"새 의견");
            await undo();
            assert.equal(claim.hitl_note,"기존 의견");
            assert.deepEqual(ops,["save","undo"]);
          })();
        """)

    def test_dispute_undo_is_available_for_five_seconds(self):
        constants = "\n".join(re.findall(
            r"const (?:FEEDBACK_UNDO_GRACE_MS|DISPUTE_UNDO_MS|UNDO_GRACE_MS) = [^;]+;", self.script))
        self.probe(["showToast", "localDispute", "saveDispute"], constants + """
          const state = {profile:{}};
          const claim = {claim:"주장",hitl_note:"이전 의견"};
          const activeAnalysis = {analysis:{claim_checks:[claim]}};
          let undoTimer, pendingUndo, expiry;
          const document = {body:{append(){}}};
          const toast = {}, undo = {};
          const $ = key => key === "#toast" ? toast : key === "#toastUndo" ? undo :
            key === "dialog[open]" ? null : {focus(){}};
          const renderClaimChecks = () => {};
          const setTimeout = (fn,ms) => { expiry = {fn,ms}; };
          saveDispute(0,"맥락이 빠졌어요");
          assert.equal(claim.hitl_note,"맥락이 빠졌어요");
          assert.equal(expiry.ms,5000);
          assert.equal(undo.hidden,false);
          pendingUndo();
          assert.equal(claim.hitl_note,"이전 의견");
          expiry.fn();
          assert.equal(toast.hidden,true);
          assert.equal(pendingUndo,null);
        """)
