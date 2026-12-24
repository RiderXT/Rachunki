"""Pobiera ikony z oficjalnego Supercell Fan Kit do /data/icons (tylko brakujące).
Strona nieoficjalna: https://supercell.com/en/fan-content-policy/"""
import json
import time
import urllib.request
from pathlib import Path

CDN = "https://media.ffycdn.net/eu/supercell/{}.png?width=128"
IDS = {}
for pair in """
archerqueen:gbNgArDD27HqhShCgvoC barbarianking:WyTCEBPaT8UBkuMDrhc9 grandwarden:JAhvhDizB7sKBvMbARZv royalchampion:UkwPSLhp7wkAbrVQapjH
dragonduke:sd7gDwbNdF5iduUkiDS8 minionprince:zLs4FUDBKDjsLrv8U2J1
heroictorch:Kf4wALfJUNJSCKVggrPe meteorstaff:fjH7ChuR2dd68v9oG1ru stickhorse:1pcS4MhAR65PnXo7kr2Y stunblaster:XU9j4gRc4ZFYGhZunT75
nobleiron:4tBqdbcebvQjYJQzLrGH revengedeck:PuTccsyp4GZ3VzNtHJa1
actionfigure:PTd8RRmFTKsH9vUP98qL archerpuppet:G99Kon8fPwi9iwuqdSiz barbarianpuppet:z3vtbAFPDutkj2ms6iNM blizzardaxe:e5usi2K3BCDdu6prYkAf
darkorb:94mxPG9QsoEZxU7YAUfx darkcrown:JhTVb4Y3hfnpZN6dmaDZ earthquakeboots:upG7hj5NAE3nY4XRt23n electroboots:N8bGNjoRcTf2Q9dtAahk
electrofangs:Yjsrf9c5ZWifJvaJPcSq eternaltome:H1qq9yXGfbz6ZwTGuxQs fireball:LN7MmoPzHCKgXv1oMe3s fireheart:uW6CoquGWYK2xau6qgoz
flameblower:jcJuZEkjyrfXsrj7ggQC frostflake:J5jCXrgZG52csP1trFCM frozenarrow:E8QoiZv7ASaLb52honXn giantarrow:ho7Tsf3QLTCKBxB5TKtH
giantgauntlet:XUTVeaSWY49A8r8vTgJh hastevial:r1J581K5JfUPGVpWDN45 healerpuppet:DpSGEJ9mpuwmgoeNF2LL healingtome:W6icw7aWyG2ZKcYH4Wzj
henchmenpuppet:aZUDPQMXEZL3BLVwKHgA hogriderpuppet:HiTL6pMUNLyuyumK2obB invisibilityvial:DoPzDEH88euWA7uBbAN2 lavaloonpuppet:svWWT9XHhEERV635uJe7
lifegem:6TH61u52n3DCBF3tpmL9 magicmirror:imQG1Pr43wn4bBsrxbuJ metalpants:WgNawAjNSest2ATLukw1 monolitharrow:4n1MHWSSq1JrD8yuGeGF
portalpendant:B68K3TDRmPDSEcZrsH6v ragegem:KPWpUNeCeZ3uFCV7Wys2 ragevial:CRW4X3FoaTpMgMG8z4gY rocketbackpack:R42342kHKGWxMGsKwGHB
rocketspear:yCeCi4miV685fb5ZLsbc royalgem:F8KLJGvNMY82qcKvjuox seekingshield:9AoJDzHarE1eTKpTBzTV snakebracelet:f82DPpieWERbFbt1JsVh
spikyball:prwWtENX2mXKJqpQ59nx vampstache:xVvwVgixdDVPX5Y5ajhT
angryjelly:ZY4GBKJtriCRVdpuBgvt apprenticewarden:7rKWg7ig7a7CpH1Pa1A7 archer:iJyG2xQ3izyyYQEjPyaz babydragon:PofCVkvgQe6tD9cZWRi6
balloon:pzedtKtAECxamf3vRBN6 barbarian:aKXDZ14buktGRtmzKC7q battleblimp:GQ1gD1MeQBD4RdJibDDx battledrill:U4trbDcTGsGVRvayyMqD
bowler:uA2c64QsxcQ5GzqwmqXU diggy:bwKgWuqbhJENQga4Puij dragon:cjrQXhMsq9LANfRUe9vt dragonrider:cxRTT81NxbvTspWq4BjZ druid:dQGSzwBa73fvLYVZdtrp
electrodragon:o7Xeu5wU5bxt2GwQQCYL electroowl:wuWZJEjbSWJawgodp9or electrotitan:DSaB17Zp1wWSzXtFrxUN flameflinger:eYYh1piJ5677gMQ6nFDN
frosty:FwmAsp7yVFvw8GJVpVEa furnace:C8xPoBFesZUJKspRc8EP giant:8knTEGdRW3sBRpYUYnKz goblin:EhykjL7R2H8FTTLajVyA golem:NXb755DxyHuKqdUiMPaP
greedyraven:Bzwc56omFSPiKxHarbqK headhunter:G4H33kWW84CLgnJ8XV67 healer:khxLDCjKRHVTTwUkMELm hogrider:j4rNQ5b5spFtesefx1d5
icegolem:5o8L2nqLsmCUANRwuTji lassi:iBuYtUPpccbvGhL668ws lavahound:1ukzJPWz5s14fRju9UpR loglauncher:oCAXkkU1pkmGwq4v4uAh
meteorgolem:rdk6uMJZCo97HqbUK6RE mightyyak:582CZW2g8LsKdbgNXgNa miner:aAX3G2TTiJeeJKsJ9ryR minion:ppDQoiyzQs4ycDPDbBv9 pekka:xdATVE9wiuWJQr9jmxcL
phoenix:LZN43Y6ZV7uavkLL2cQ2 poisonlizard:heSRvJXy1LXsJjX7dbxX rootrider:RU62YszUtdey3YGcNH4X ruinwitch:txi6UDuPP8S8kvyYDFJi
siegebarracks:CaDaFuVctEzNm7r42mDP skywagon:GBMZLA6xYQ5LTEYiEtrr sneezy:Q8zKTRDHsJrrfNBnCK63 spiritfox:ZBJNXV2aggNckQjALg9y
stoneslammer:tyhp3u41KQe72jqu2Hhd thrower:LPR9C6o9TV5Kb1eACW88 trooplauncher:HiDZ3pjinZXkQExN3XYm unicorn:ZHgNNcVFTVPVNeatfk2B
valkyrie:NZnPdaYdehsARB1VKTdc wallbreaker:YhMsAEUoAghXUUFRD5Am wallwrecker:5MuGEwqasGcdXcso7Qb9 witch:4rtnXwdAqFkDhr97o98z
wizard:i9n3Kwxq4rDqybybgswW yeti:ao1Zrg857YSFgBkiRi1N
angryspell:Ju3Veswin3SmTibwxNDr batspell:DfTUjD23FgBrFmTKm59J clonespell:itmF63FpmGTicQUNm8WK earthquakespell:iGrm8yhEkyJFCAgpXgzc
freezespell:spMp1Crc26orZgb3vauK hastespell:GzBUAtgiCazF5zEzhhqc healingspell:k9h7UPbJBL8EppvTbvUT heroicspell:ALozuYPaPBzF4x7ihdWe
iceblockspell:nX4SyQChjCW7FZPKyhWN invisibilityspell:sCJoioqiFBjn8yEeydkG jumpspell:VNUGZjaePkbbRnFb7obN lightningspell:KGWTME4hXzo8U3vKHx29
overgrowthspell:RNeC8jmyd4ppbjfG1ont poisonspell:BNJjfWFy4HRm4XPvLWuK ragespell:FM8DRbDKjA8iBYmqSjqg recallspell:4ZjpnpCN2haDdAdWug7B
revivespell:dmiG69Yai55i8x247ENb skeletonspell:wkF7wuwt7XFExi1PU8Ez totemspell:iTCd5qxzuinBaTVEfbf4
barchsquad:5AH4ohCWybmPSA13p9P8 giantwizardsquad:jRpSQ7SLBzUjPvMeEuPK wallbreakersquad:sp424efiuhd9aoha6HAE minionsquad:tJy56z4mv2429SevBmvC balloonsquad:J93RRcUoirtbgKVT19nx golemwitchsquad:ZSZshfb2ufwHJq5XEbAH hogridersquad:9bvWwffanSHH86dCpCb1 minersquad:6zQzZov42oWPKSonvQ7F healersquad:4REiJhN7fVyKcFoCtzmV pekkaetitansquad:vzVUAm1jsg3d8jcgYDNx dragonsquad:vRbp4e7GEw2xxGnoV8y1 babydragonsquad:cuNtGTPrrHpR7aExEvHq
townhall1:YdaeTe13hddqLfbF1AWa townhall2:jc1x2Pgqmi17UxKxbAtM townhall3:hafRdqGsDdTzmSwppBrs townhall4:cnS9Vf1ie95AvehZCthr townhall5:agx8WigPyxC3twEF1vSp townhall6:3N2KrrM4VTTFxEKFsDxb townhall7:hkqAoNsvFEPx9YmNbFzJ townhall8:EkiXEgNaJBf65dtRjyxo townhall9:CRe5ypSFfDZ6eUPMxu7E townhall10:33QB5s8vS4cJ9pMmJW6w townhall11:Edcg6B2SmVhYK88jPe1z townhall12:jDacTa8fr4ZXXKmaA85F townhall13:jK8EyFyguX5xreGrVWWW townhall14:3XUhvbLXbWUTRXLwwcS3 townhall15:1Dm7UFiA7AQF4x6aSkZm townhall16:8g1jsLJBbjbDupP2Zoo3 townhall17:NXWkAcbJgf9H8CNEeqRD townhall18:wE3QHf42wR2iu2tUsmF3 townhall19:oofQJnpBFEdkjXgU1zhr
""".split():
    name, key = pair.split(":")
    IDS[name] = key


def fetch(folder):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    failed = 0
    for name, key in IDS.items():
        target = folder / (name + ".png")
        if target.is_file():
            continue
        try:
            req = urllib.request.Request(CDN.format(key), headers={"User-Agent": "ha-coc/0.1", "Accept": "image/png"})
            data = urllib.request.urlopen(req, timeout=20).read()
            if not data.startswith(b"\x89PNG"):
                raise ValueError("to nie PNG")
            target.write_bytes(data)
        except Exception as e:  # brak ikony nie może zatrzymać dodatku
            failed += 1
            print(f"Ikona {name}: {e}", flush=True)
        time.sleep(0.2)
    print(f"Ikony: {len(IDS) - failed}/{len(IDS)}", flush=True)


CK = "https://raw.githubusercontent.com/ClashKingInc/ClashKingAssets/main/assets/{}"


def fetch_buildings(folder):
    """Grafiki budynków, pułapek, strażników i pomocników z ClashKingAssets (tylko brakujące)."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    paths = json.loads((Path(__file__).parent / "icons_ck.json").read_text())
    done = {}
    failed = 0
    for slug, rel in paths.items():
        target = folder / (slug + ".webp")
        if target.is_file():
            continue
        try:
            if rel in done:
                data = done[rel]
            else:
                req = urllib.request.Request(CK.format(rel.replace("'", "%27")), headers={"User-Agent": "ha-coc/0.1"})
                data = urllib.request.urlopen(req, timeout=20).read()
                if data[:4] != b"RIFF":
                    raise ValueError("to nie WebP")
                done[rel] = data
                time.sleep(0.1)
            target.write_bytes(data)
        except Exception as e:
            failed += 1
            print(f"Grafika {slug}: {e}", flush=True)
    print(f"Grafiki budynków: {len(paths) - failed}/{len(paths)}", flush=True)


EXTRA = {   # pojedyncze ikony wskazane przez użytkownika (pobierane na jego urządzeniu, nie trzymane w repozytorium)
    "supercharge": "https://static.wikia.nocookie.net/clashofclans/images/8/86/Icon_Supercharge.png/revision/latest/thumbnail-down/width/14/height/20?cb=20240909141818",
}


def fetch_extra(folder):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    for slug, url in EXTRA.items():
        target = folder / (slug + ".png")
        if target.is_file():
            continue
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "ha-coc/0.1"})
            data = urllib.request.urlopen(req, timeout=20).read()
            if data[:4] != b"\x89PNG":
                raise ValueError("to nie PNG")
            target.write_bytes(data)
        except Exception as e:
            print(f"Ikona {slug}: {e}", flush=True)
