import java.net.URL;
import java.nio.file.Files;
import java.nio.file.Paths;
import java.io.OutputStream;

public class DownloadGradle {
    public static void main(String[] args) throws Exception {
        URL url = new URL("https://services.gradle.org/distributions/gradle-8.2-all.zip");
        try (OutputStream os = Files.newOutputStream(Paths.get("D:/RajOS/android-companion/gradle/wrapper/gradle-8.2-all.zip"))) {
            byte[] buffer = new byte[4096];
            int bytesRead;
            try (java.io.InputStream is = url.openStream()) {
                while ((bytesRead = is.read(buffer)) != -1) {
                    os.write(buffer, 0, bytesRead);
                }
            }
        }
        System.out.println("Downloaded successfully");
    }
}