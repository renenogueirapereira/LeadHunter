MOCK_LEADS = [
    {"name":"Instituto Vida Cardio","username":"vidacardio","company":"Instituto Vida Cardio","niche":"Cardiologia","location":"São Paulo, SP","country":"Brasil","language":"Português","followers":18000,"source":"google","source_url":"https://example.com/vidacardio","profile_url":"https://instagram.com/vidacardio","website":"https://vidacardio.example","email":"contato@vidacardio.example","phone":"+551130001800","bio":"Clínica especializada em cardiologia preventiva.","score":92},
    {"name":"Cardio Norte","username":"cardionorte","company":"Cardio Norte","niche":"Cardiologia","location":"Recife, PE","country":"Brasil","language":"Português","followers":8200,"source":"google","source_url":"https://example.com/cardionorte","profile_url":"https://instagram.com/cardionorte","website":"https://cardionorte.example","email":"contato@cardionorte.example","bio":"Atendimento cardiológico e exames.","score":88},
    {"name":"Dr. André Souza","username":"draandresouza","company":"Clínica Dr. André","niche":"Cardiologia","location":"Curitiba, PR","country":"Brasil","language":"Português","followers":6500,"source":"instagram","source_url":"https://example.com/andre","profile_url":"https://instagram.com/draandresouza","website":"https://clinicaandre.example","bio":"Cardiologista, prevenção e saúde do coração.","score":84},
    {"name":"Pulse Cardiology","username":"pulsecardio","company":"Pulse Cardiology","niche":"Cardiology","location":"Austin, TX","country":"Estados Unidos","language":"English","followers":22000,"source":"google","source_url":"https://example.com/pulse","profile_url":"https://instagram.com/pulsecardio","website":"https://pulsecardio.example","email":"hello@pulsecardio.example","bio":"Preventive cardiology practice.","score":78},
    {"name":"Clínica Vascular Sul","username":"vascularsul","company":"Clínica Vascular Sul","niche":"Angiologia","location":"Porto Alegre, RS","country":"Brasil","language":"Português","followers":4800,"source":"google","source_url":"https://example.com/vascularsul","profile_url":"https://instagram.com/vascularsul","website":"https://vascularsul.example","bio":"Tratamento vascular e prevenção.","score":69},
]

# Expand the compact demo dataset deterministically without inventing real business data.
_EXTRA_DEMOS = [
    ("Clínica Coração RS", "cardior", "Cardiologia", "Caxias do Sul, RS", 12500, "google", 86),
    ("Instituto Arritmia", "arritmia","Cardiologia","Belo Horizonte, MG",9500,"instagram",83),
    ("Cardio Campinas","cadiocampinas","Cardiologia","Campinas, SP",31000,"google",81),
    ("Saúde do Coração RJ","sadecora","Cardiologia","Rio de Janeiro, RJ",7400,"instagram",79),
    ("Dr. João Almeida","joaoalmeidacardio","Cardiologia","Salvador, BA",520,"google",58),
    ("Academia Vital","academiavital","Fitness","São Paulo, SP",80000,"instagram",45),
    ("Clinica Dente Feliz","dentefeliz","Odontologia","Brasília, DF",14000,"google",52),
    ("Heart Hub Lisbon","hearthub","Cardiology","Lisboa","Portugal","English",19000,"google",76),
]

for item in _EXTRA_DEMOS:
    if len(item) == 7:
        name, username, niche, location, followers, source, score = item
        country, language = "Brasil", "Português"
        MOCK_LEADS.append({"name":name,"username":username,"company":name,"niche":niche,"location":location,"country":country,"language":language,"followers":followers,"source":source,"source_url":f"https://example.com/{username}","profile_url":f"https://instagram.com/{username}","bio":f"Perfil profissional de demonstração para {niche}.","score":score})
    else:
        name, username, niche, location, country, language, followers, source, score = item
        MOCK_LEADS.append({"name":name,"username":username,"company":name,"niche":niche,"location":location,"country":country,"language":language,"followers":followers,"source":source,"source_url":f"https://example.com/{username}","profile_url":f"https://instagram.com/{username}","bio":f"Perfil profissional fictício de demonstração para {niche}.","score":score})
