package episodes

import (
	"sort"
	"strings"

	"github.com/oLdpZ/diario-gilda/app/internal/addondata"
	"github.com/oLdpZ/diario-gilda/app/internal/combatlog"
)

// Limiti delle liste di uno scontro (il pacchetto resta piccolo).
const (
	maxColpi   = 8
	maxAbilita = 12
	maxGrazia  = 6
	scontroPad = 2 // secondi attorno all'incontro
)

// Colpo e' un colpo di uno scontro: chi, con che cosa, su chi, quanto, se critico.
type Colpo struct {
	Who    string `json:"who"`
	Spell  string `json:"spell"`
	Target string `json:"target"`
	Amount int64  `json:"amount"`
	Crit   bool   `json:"crit"`
}

// Grazia e' il colpo di grazia: l'ultimo colpo prima della morte di un nemico.
type Grazia struct {
	Vittima string `json:"vittima"`
	Who     string `json:"who"`
	Spell   string `json:"spell"`
	Amount  int64  `json:"amount"`
	Crit    bool   `json:"crit"`
}

// Scontro riassume un incontro con un boss visto da tutto il gruppo, non solo
// dal giocatore: serve al Cronista per raccontare la battaglia colpo per colpo.
type Scontro struct {
	Boss          string      `json:"boss"`
	From          int64       `json:"from"`
	To            int64       `json:"to"`
	Ok            bool        `json:"ok"`
	Colpi         []Colpo     `json:"colpi"`   // il colpo piu' forte di ogni alleato
	Critici       []NameCount `json:"critici"` // quanti critici ha messo a segno ogni alleato
	ColpoNemico   *Colpo      `json:"colpoNemico,omitempty"`
	ColpiDiGrazia []Grazia    `json:"colpiDiGrazia"` // nemici abbattuti e chi li ha finiti
	Caduti        []string    `json:"caduti"`        // alleati morti nello scontro
	Abilita       []NameCount `json:"abilita"`       // "Nemico: Incantesimo" lanciati dai nemici
}

// finestra e' l'intervallo [lo, hi] in secondi epoch di un incontro.
type finestra struct{ lo, hi int64 }

// incontri restituisce gli eventi encounter della sessione con la loro finestra.
func incontri(s addondata.Session) []addondata.Event {
	var out []addondata.Event
	for _, e := range s.Events {
		if e.K != "encounter" {
			continue
		}
		if _, ok := e.Fields["ok"].(bool); !ok {
			continue
		}
		out = append(out, e)
	}
	return out
}

func finestraDi(e addondata.Event) finestra {
	return finestra{fieldInt(e.Fields, "from", e.T) - scontroPad, fieldInt(e.Fields, "to", e.T) + scontroPad}
}

// nomeBreve toglie il reame: "Lestat-Delacroix-Normal-EU" -> "Lestat".
func nomeBreve(n string) string {
	if i := strings.IndexByte(n, '-'); i > 0 {
		return n[:i]
	}
	return n
}

// padroni impara dal blocco avanzato di chi sono i famigli: GUID del famiglio -> nome del padrone.
func padroni(evs []combatlog.Event) map[string]string {
	nomi := map[string]string{} // GUID del giocatore -> nome
	for _, e := range evs {
		if strings.HasPrefix(e.SrcGUID, "Player-") && e.SrcName != "" {
			nomi[e.SrcGUID] = nomeBreve(e.SrcName)
		}
		if strings.HasPrefix(e.DstGUID, "Player-") && e.DstName != "" {
			nomi[e.DstGUID] = nomeBreve(e.DstName)
		}
	}
	out := map[string]string{}
	for _, e := range evs {
		if strings.HasPrefix(e.InfoGUID, "Pet-") && strings.HasPrefix(e.OwnerGUID, "Player-") && nomi[e.OwnerGUID] != "" {
			out[e.InfoGUID] = nomi[e.OwnerGUID]
		}
	}
	return out
}

// nomeAlleato e' nomeBreve, con "(famiglio di X)" per i famigli: non sono giocatori della gilda.
func nomeAlleato(name, guid string, pad map[string]string) string {
	if strings.HasPrefix(guid, "Pet-") && name != "" {
		if p := pad[guid]; p != "" {
			return nomeBreve(name) + " (famiglio di " + p + ")"
		}
		return nomeBreve(name) + " (famiglio)"
	}
	return nomeBreve(name)
}

func alleato(guid string, flags uint32) bool {
	return flags&hostileFlag == 0 && (strings.HasPrefix(guid, "Player-") || strings.HasPrefix(guid, "Pet-"))
}

// BuildScontri crea un riassunto per ogni incontro con un boss della sessione,
// con le righe del registro di tutti i partecipanti (vedi Relevant).
func BuildScontri(s addondata.Session, evs []combatlog.Event) []Scontro {
	out := []Scontro{}
	for _, inc := range incontri(s) {
		w := finestraDi(inc)
		name, _ := inc.Fields["name"].(string)
		ok, _ := inc.Fields["ok"].(bool)
		sc := Scontro{Boss: name, From: w.lo + scontroPad, To: w.hi - scontroPad, Ok: ok,
			Colpi: []Colpo{}, Critici: []NameCount{}, ColpiDiGrazia: []Grazia{}, Caduti: []string{}, Abilita: []NameCount{}}
		start := sort.Search(len(evs), func(i int) bool { return evs[i].Time.Unix() >= w.lo })
		end := start
		for end < len(evs) && evs[end].Time.Unix() <= w.hi {
			end++
		}
		pad := padroni(evs[start:end])
		top := map[string]Colpo{}
		crit := map[string]int{}
		last := map[string]Colpo{} // GUID del nemico -> ultimo colpo ricevuto
		abil := map[string]int{}
		var nemico *Colpo
		for i := start; i < len(evs) && evs[i].Time.Unix() <= w.hi; i++ {
			e := evs[i]
			switch {
			case isDamage(e.Sub) && !strings.HasPrefix(e.Sub, "ENVIRONMENTAL_") && e.Amount > 0:
				c := Colpo{Who: nomeBreve(e.SrcName), Spell: spellOf(e), Target: nomeBreve(e.DstName), Amount: e.Amount, Crit: e.Crit}
				if alleato(e.SrcGUID, e.SrcFlags) {
					c.Who = nomeAlleato(e.SrcName, e.SrcGUID, pad)
					if c.Who == "" {
						continue
					}
					if t, seen := top[c.Who]; !seen || c.Amount > t.Amount {
						top[c.Who] = c
					}
					if c.Crit {
						crit[c.Who]++
					}
					if e.DstFlags&hostileFlag != 0 {
						last[e.DstGUID] = c
					}
				} else if e.SrcFlags&hostileFlag != 0 && alleato(e.DstGUID, e.DstFlags) {
					c.Target = nomeAlleato(e.DstName, e.DstGUID, pad)
					if nemico == nil || c.Amount > nemico.Amount {
						cc := c
						nemico = &cc
					}
				}
			case e.Sub == "SPELL_CAST_SUCCESS" && e.SrcFlags&hostileFlag != 0 && e.SpellName != "" && e.SrcName != "":
				abil[e.SrcName+": "+e.SpellName]++
			case e.Sub == "UNIT_DIED":
				if alleato(e.DstGUID, e.DstFlags) {
					sc.Caduti = append(sc.Caduti, nomeAlleato(e.DstName, e.DstGUID, pad))
				} else if c, seen := last[e.DstGUID]; seen && len(sc.ColpiDiGrazia) < maxGrazia {
					sc.ColpiDiGrazia = append(sc.ColpiDiGrazia, Grazia{Vittima: e.DstName, Who: c.Who, Spell: c.Spell, Amount: c.Amount, Crit: c.Crit})
				}
			}
		}
		for _, c := range top {
			sc.Colpi = append(sc.Colpi, c)
		}
		sort.Slice(sc.Colpi, func(i, j int) bool {
			if sc.Colpi[i].Amount != sc.Colpi[j].Amount {
				return sc.Colpi[i].Amount > sc.Colpi[j].Amount
			}
			return sc.Colpi[i].Who < sc.Colpi[j].Who
		})
		if len(sc.Colpi) > maxColpi {
			sc.Colpi = sc.Colpi[:maxColpi]
		}
		sc.Critici = sortedCounts(crit)
		sc.ColpoNemico = nemico
		sc.Abilita = sortedCounts(abil)
		if len(sc.Abilita) > maxAbilita {
			sc.Abilita = sc.Abilita[:maxAbilita]
		}
		out = append(out, sc)
	}
	return out
}
