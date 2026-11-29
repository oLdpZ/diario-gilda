package episodes

import (
	"path/filepath"
	"reflect"
	"testing"

	"github.com/oLdpZ/diario-gilda/app/internal/addondata"
	"github.com/oLdpZ/diario-gilda/app/internal/combatlog"
)

func bossSess() addondata.Session {
	return sess(addondata.Event{T: at(21, 0, 9), K: "encounter", Fields: map[string]any{
		"from": at(21, 0, 0), "to": at(21, 0, 9), "ok": true, "name": "High Inquisitor Whitemane"}})
}

func TestScontroWhitemane(t *testing.T) {
	all := load(t, filepath.Join("testdata", "boss.txt"))
	s := bossSess()
	// il filtro tiene le righe degli altri solo dentro l'incontro
	keep := Relevant(s)
	var evs []combatlog.Event
	for _, e := range all {
		if keep(e) {
			evs = append(evs, e)
		}
	}
	if len(evs) != len(all)-1 {
		t.Fatalf("righe tenute %d su %d", len(evs), len(all))
	}
	got := BuildScontri(s, evs)
	if len(got) != 1 {
		t.Fatalf("scontri: %d", len(got))
	}
	sc := got[0]
	if sc.Boss != "High Inquisitor Whitemane" || !sc.Ok || sc.From != at(21, 0, 0) || sc.To != at(21, 0, 9) {
		t.Fatalf("testa: %+v", sc)
	}
	if want := (Colpo{Who: "Gino", Spell: "Ambush", Target: "Scarlet Commander Mograine", Amount: 514, Crit: true}); sc.Colpi[0] != want {
		t.Fatalf("colpo piu' forte: %+v", sc.Colpi[0])
	}
	if len(sc.Colpi) != 3 || sc.Colpi[1].Who != "Mara" || sc.Colpi[1].Amount != 126 || sc.Colpi[2].Who != "Abanar (famiglio di Mara)" {
		t.Fatalf("colpi: %+v", sc.Colpi)
	}
	if !reflect.DeepEqual(sc.Critici, []NameCount{{"Abanar (famiglio di Mara)", 1}, {"Gino", 1}, {"Mara", 1}}) {
		t.Fatalf("critici: %+v", sc.Critici)
	}
	wantG := []Grazia{{Vittima: "High Inquisitor Whitemane", Who: "Mara", Spell: "Mischia", Amount: 78},
		{Vittima: "Scarlet Commander Mograine", Who: "Gino", Spell: "Ambush", Amount: 514, Crit: true}}
	if !reflect.DeepEqual(sc.ColpiDiGrazia, wantG) {
		t.Fatalf("colpi di grazia: %+v", sc.ColpiDiGrazia)
	}
	if !reflect.DeepEqual(sc.Caduti, []string{"Abanar (famiglio di Mara)"}) {
		t.Fatalf("caduti: %+v", sc.Caduti)
	}
	if sc.ColpoNemico == nil || sc.ColpoNemico.Who != "Scarlet Commander Mograine" || sc.ColpoNemico.Amount != 175 {
		t.Fatalf("colpo nemico: %+v", sc.ColpoNemico)
	}
	if !reflect.DeepEqual(sc.Abilita, []NameCount{{"High Inquisitor Whitemane: Scarlet Resurrection", 1}}) {
		t.Fatalf("abilita: %+v", sc.Abilita)
	}
}

func TestScontriSenzaIncontri(t *testing.T) {
	if got := BuildScontri(sess(), load(t, filepath.Join("testdata", "boss.txt"))); len(got) != 0 {
		t.Fatalf("scontri: %+v", got)
	}
}
