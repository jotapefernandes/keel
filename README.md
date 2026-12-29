<p align="center">
  <img src="docs/banner.jpg" alt="Keel: seu Moodle em pastas, na ordem de estudo" width="100%">
</p>

<p align="center">
  <a href="#-instalar"><b>Instalar</b></a> ·
  <a href="#-como-funciona"><b>Como funciona</b></a> ·
  <a href="#-na-barra-de-menus"><b>Barra de menus</b></a> ·
  <a href="#-privacidade-e-segurança"><b>Privacidade</b></a> ·
  <a href="#english"><b>English</b></a>
</p>

O Keel copia os materiais do seu Moodle para pastas numeradas, organizadas por semestre, avisa o que é novo e guarda as versões antigas. Não é um produto oficial do Moodle nem de nenhuma escola.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/app-dark.png">
    <img src="docs/app-light.png" alt="Tela inicial do Keel com o resumo e os últimos arquivos (dados de exemplo)" width="100%">
  </picture>
</p>

## ✨ O que você ganha

| Recurso | Como funciona |
|---|---|
| 📚 **Ordem de estudo** | Pastas e arquivos numerados como na página da disciplina. |
| 🗓️ **Semestres** | Cada disciplina no seu lugar, e você pode trocar. |
| 🔔 **Avisos** | Notificação de arquivo novo, versão nova e anúncio. |
| 🗂️ **Nada se perde** | Arquivo alterado vira um segundo arquivo, marcado como versão nova. |
| 🧭 **Linha do tempo** | Um índice com tudo, para abrir no navegador. |
| 📅 **Agenda** | Aulas, salas e provas do calendário da escola; o que já acabou vai para "Finalizadas". |
| 🔎 **Matrícula** | Todas as disciplinas do seu Moodle, por nome ou professor, dizendo se dá para se matricular sozinho. |
| 📄 **Arquivos** | Tudo o que foi baixado, filtrado por disciplina ou por quem enviou. |
| ❓ **Manual no app** | Primeiros passos, tour guiado e busca. |
| 🌍 **Dois idiomas** | Interface em português e inglês. |

## 📥 Instalar

Precisa do macOS 14 ou mais novo. Cole no Terminal:

```bash
curl -fsSL https://raw.githubusercontent.com/jotapefernandes/keel/main/install.sh | bash
```

Se faltarem as Command Line Tools da Apple, o instalador abre a janela delas. Depois é só rodar o comando de novo. O app é compilado no seu Mac e instalado em `~/Applications`.

## 🧭 Como funciona

1. **Conecte.** Informe o endereço do seu Moodle e clique em **Entrar no Moodle**. O login acontece numa janela do sistema. O Moodle precisa ter o serviço de aplicativo móvel ativado.
2. **Escolha.** Marque as disciplinas em **Minhas disciplinas**.
3. **Sincronize.** À mão, ou sozinho enquanto o app estiver aberto.

<details>
<summary><b>Outras disciplinas (sem matrícula)</b></summary>
<br>
Vem desligada. Ligada, ela procura disciplinas abertas a visitantes sem senha, o que gera muitos pedidos ao servidor da sua escola: confira as regras de uso antes.
</details>

## 🧩 Na barra de menus

<p align="center">
  <img src="docs/menu.png" alt="Painel do Keel na barra de menus: claro, escuro e sincronizando (dados de exemplo)" width="100%">
</p>

<p align="center"><sub>As telas usam disciplinas inventadas.</sub></p>

## 🔒 Privacidade e segurança

- O app só lê o Moodle. O token de acesso fica no Keychain do Mac.
- Nada é enviado a outro servidor, exceto a consulta de atualização ao GitHub e, se você ligar, a leitura do link do calendário da escola.
- Imagens `.svg` e páginas `.xhtml` do curso são salvas com `.txt` no fim, porque o navegador executaria o script delas; páginas `.html` baixadas não rodam script e só exibem vídeos do YouTube, Vimeo e Dailymotion.
- O link do calendário é pessoal e fica no Keychain. O Calendário do Mac só é lido, e só se você permitir.
- O app procura versão nova ao abrir e a cada 6 horas, compila no seu Mac e reabre. Dá para desligar em **Ajustes**.
- As atualizações automáticas pedem uma etiqueta assinada com a chave em `release_signers`. **A instalação pelo comando acima não tem essa garantia**: ela executa o que estiver neste repositório.

## 🛠️ Desenvolvimento

```bash
/usr/bin/python3 -m unittest
```

---

## English

Keel is an unofficial macOS app that copies your Moodle course files into numbered folders by semester, tells you what is new and keeps old versions. Interface in Portuguese and English, with a built-in guide and tour, a school-calendar schedule (classes, rooms, exams), a course finder that says whether you can self-enrol, and file filtering by course or uploader. Requires macOS 14+ and a Moodle with the mobile app service enabled.

Install with the command in [Instalar](#-instalar): the app is built on your own Mac. Automatic updates require a signed tag; the one-line installer does not, so it runs whatever is in this repository.

## Licença / License

[MIT](LICENSE)
