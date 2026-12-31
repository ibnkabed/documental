//! The grammar checker: LanguageTool on its private Java, inside this process, no network. Java starts
//! with the first text to check. After a quarter of an hour without one the checkers are dropped and
//! their memory given back; the next text makes them again.

use documental_spell::grammar::Mark;
use jni::objects::{GlobalRef, JObject, JString, JValue};
use jni::{InitArgsBuilder, JNIEnv, JNIVersion, JavaVM};
use std::collections::HashMap;
use std::path::{Path, PathBuf};
use std::sync::mpsc::{Receiver, RecvTimeoutError, Sender, channel};
use std::sync::{Mutex, OnceLock, PoisonError};
use std::time::Duration;

/// Without a text for this long, the checkers' memory is given back.
const REST: Duration = Duration::from_secs(15 * 60);
/// LanguageTool's spellers: silent where the computer's own speller has the language, at work where it has not.
const SPELLERS: [&str; 3] = ["HUNSPELL_RULE_AR", "MORFOLOGIK_RULE_EN_US", "MORFOLOGIK_RULE_EN_GB"];
/// LanguageTool's own rules that mark right text, one a line (`grammar\off.txt`).
const OFF: &str = "off.txt";

struct Ask {
    text: String,
    language: String,
    answer: Sender<Option<Vec<Found>>>,
}

/// A mark with the rule that made it.
#[derive(Clone, Debug)]
pub struct Found {
    pub rule: String,
    pub mark: Mark,
}

fn door() -> Option<Sender<Ask>> {
    static DOOR: OnceLock<Mutex<Option<Sender<Ask>>>> = OnceLock::new();
    DOOR.get_or_init(|| {
        let made = crate::home().map(|h| h.join("LanguageTool")).filter(|p| p.join("languagetool-server.jar").is_file()).and_then(|tool| {
            let (send, receive) = channel();
            // Java's compiler and LanguageTool's rules go deep.
            std::thread::Builder::new().name("grammar-java".into()).stack_size(64 << 20).spawn(move || serve(&tool, &receive)).ok()?;
            Some(send)
        });
        Mutex::new(made)
    })
    .lock()
    .unwrap_or_else(PoisonError::into_inner)
    .clone()
}

/// The marks of `text`, or `None` when the checker is not here or failed.
#[must_use]
pub fn check(text: &str, language: &str) -> Option<Vec<Mark>> {
    Some(find(text, language)?.into_iter().map(|f| f.mark).collect())
}

/// The marks of `text` with their rules.
#[must_use]
pub fn find(text: &str, language: &str) -> Option<Vec<Found>> {
    let (answer, wait) = channel();
    door()?.send(Ask { text: text.to_string(), language: language.to_string(), answer }).ok()?;
    wait.recv().ok()?
}

fn serve(tool: &Path, asks: &Receiver<Ask>) {
    let mut vm: Option<JavaVM> = None;
    let mut checkers: HashMap<String, GlobalRef> = HashMap::new();
    loop {
        let ask = if checkers.is_empty() {
            match asks.recv() {
                Ok(ask) => ask,
                Err(_) => return,
            }
        } else {
            match asks.recv_timeout(REST) {
                Ok(ask) => ask,
                Err(RecvTimeoutError::Timeout) => {
                    checkers.clear();
                    if let Some(mut env) = vm.as_ref().and_then(|vm| vm.attach_current_thread_permanently().ok()) {
                        let _ = env.call_static_method("java/lang/System", "gc", "()V", &[]);
                    }
                    continue;
                }
                Err(RecvTimeoutError::Disconnected) => return,
            }
        };
        if vm.is_none() {
            install_rules(tool);
            vm = start(tool);
        }
        let found = vm.as_ref().and_then(|vm| {
            let mut env = vm.attach_current_thread_permanently().ok()?;
            let found = env.with_local_frame(512, |env| -> jni::errors::Result<Vec<Found>> {
                let key = ask.language.clone();
                if !checkers.contains_key(&key) {
                    let made = checker(env, tool, &key)?;
                    checkers.insert(key.clone(), made);
                }
                let Some(tool) = checkers.get(&key) else { return Ok(Vec::new()) };
                marks(env, tool, &ask.text)
            });
            if env.exception_check().unwrap_or(false) {
                let _ = env.exception_clear();
            }
            found.ok()
        });
        let _ = ask.answer.send(found);
    }
}

fn start(tool: &Path) -> Option<JavaVM> {
    let dir = tool.display();
    let args = InitArgsBuilder::new()
        .version(JNIVersion::V8)
        .option(format!("-Djava.class.path={}{}{dir}", tool.join("languagetool-server.jar").display(), if cfg!(windows) { ';' } else { ':' }))
        .option("-Xmx1g")
        .option("-XX:+UseSerialGC")
        .option("-XX:MinHeapFreeRatio=10")
        .option("-XX:MaxHeapFreeRatio=20")
        // Java leaves this program's own signals alone.
        .option("-Xrs")
        .build()
        .ok()?;
    let jre = tool.join("jre");
    let library = if cfg!(windows) {
        jre.join("bin").join("server").join("jvm.dll")
    } else {
        // A Mac's Java is a bundle, or its plain contents.
        [jre.join("Contents/Home/lib/server/libjvm.dylib"), jre.join("lib/server/libjvm.dylib")].into_iter().find(|p| p.is_file())?
    };
    JavaVM::with_libjvm(args, || Ok(library)).ok()
}

/// Our rules, put where LanguageTool reads a language's own additions.
fn install_rules(tool: &Path) {
    let Some(ours) = tool.parent().map(|p| p.join("grammar")) else { return };
    for language in ["ar", "en"] {
        let theirs = tool.join("org").join("languagetool").join("rules").join(language).join("grammar_custom.xml");
        if let Ok(new) = std::fs::read(ours.join(format!("{language}.xml")))
            && std::fs::read(&theirs).ok().as_deref() != Some(new.as_slice())
        {
            let _ = std::fs::write(&theirs, new);
        }
    }
}

/// Google's English word sequences, when the user put them in the data folder: they tell "their" from "there".
fn sequences() -> Option<PathBuf> {
    Some(crate::data().join("ngrams")).filter(|p| p.join("en").is_dir())
}

fn checker(env: &mut JNIEnv, tool: &Path, language: &str) -> jni::errors::Result<GlobalRef> {
    let code = env.new_string(language)?;
    let language_ = env
        .call_static_method(
            "org/languagetool/Languages",
            "getLanguageForShortCode",
            "(Ljava/lang/String;)Lorg/languagetool/Language;",
            &[JValue::Object(&code)],
        )?
        .l()?;
    let made = env.new_object("org/languagetool/JLanguageTool", "(Lorg/languagetool/Language;)V", &[JValue::Object(&language_)])?;
    if language.starts_with("en")
        && let Some(folder) = sequences()
    {
        let path = env.new_string(folder.to_string_lossy())?;
        let file = env.new_object("java/io/File", "(Ljava/lang/String;)V", &[JValue::Object(&path)])?;
        env.call_method(&made, "activateLanguageModelRules", "(Ljava/io/File;)V", &[JValue::Object(&file)])?;
    }
    let off = tool.parent().and_then(|p| std::fs::read_to_string(p.join("grammar").join(OFF)).ok()).unwrap_or_default();
    let spells = documental_spell::speaks(language);
    for rule in off.lines().map(str::trim).filter(|l| !l.is_empty() && !l.starts_with('#') && (spells || !SPELLERS.contains(l))) {
        let rule = env.new_string(rule)?;
        env.call_method(&made, "disableRule", "(Ljava/lang/String;)V", &[JValue::Object(&rule)])?;
        env.delete_local_ref(rule)?;
    }
    env.new_global_ref(made)
}

fn text(env: &mut JNIEnv, object: &JObject, method: &str) -> jni::errors::Result<String> {
    let s = env.call_method(object, method, "()Ljava/lang/String;", &[])?.l()?;
    if s.is_null() {
        return Ok(String::new());
    }
    Ok(env.get_string(&JString::from(s))?.into())
}

fn marks(env: &mut JNIEnv, tool: &GlobalRef, checked: &str) -> jni::errors::Result<Vec<Found>> {
    let given: JObject = env.new_string(checked)?.into();
    let list = env.call_method(tool, "check", "(Ljava/lang/String;)Ljava/util/List;", &[JValue::Object(&given)])?.l()?;
    let size = env.call_method(&list, "size", "()I", &[])?.i()?;
    let mut out = Vec::new();
    for i in 0..size {
        let found = env.with_local_frame(64, |env| -> jni::errors::Result<Option<Found>> {
            let m = env.call_method(&list, "get", "(I)Ljava/lang/Object;", &[JValue::Int(i)])?.l()?;
            let from = env.call_method(&m, "getFromPos", "()I", &[])?.i()?;
            let to = env.call_method(&m, "getToPos", "()I", &[])?.i()?;
            let rule = env.call_method(&m, "getRule", "()Lorg/languagetool/rules/Rule;", &[])?.l()?;
            let rule = text(env, &rule, "getId")?;
            let message = text(env, &m, "getMessage")?.replace("<suggestion>", "«").replace("</suggestion>", "»");
            let offers = env.call_method(&m, "getSuggestedReplacements", "()Ljava/util/List;", &[])?.l()?;
            let count = env.call_method(&offers, "size", "()I", &[])?.i()?;
            let mut values = Vec::new();
            for k in 0..count.min(6) {
                let s = env.call_method(&offers, "get", "(I)Ljava/lang/Object;", &[JValue::Int(k)])?.l()?;
                values.push(env.get_string(&JString::from(s))?.into());
            }
            let (Ok(start), Ok(length)) = (usize::try_from(from), usize::try_from(to - from)) else { return Ok(None) };
            Ok(documental_spell::utf16_range(checked, start, length).map(|range| Found { rule, mark: Mark { range, message, offers: values } }))
        })?;
        out.extend(found);
    }
    Ok(out)
}
